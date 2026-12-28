import Combine
import ObjectiveC
import StoreKit
import StoreKitTest
import WebKit
import XCTest
@testable import PropGrader

// Buying with the app's own code, in the running app, against Apple's local test store (Plans.storekit: our two plans at their real prices).
// scripts/purchases.sh runs this on one simulator per iOS version. Apple's sheet itself, its sign-in and our real server are not part of it.

/// Our server for the two requests of a purchase. It lives in the test bundle, never in the app: the app's own requests end here instead of
/// on the network, because this bundle puts itself in front of every session the app makes.
final class MemberServer:URLProtocol {
    struct Order {let plan:String;let store:String}
    private static let lock=NSLock()
    private static var sold:[Order]=[]
    private static var asked=0, denied=0
    static var denials:Int {lock.withLock{denied}}
    static var orders:[Order] {lock.withLock{sold}}
    static var questions:Int {lock.withLock{asked}}
    private static var held=false,down=false,kept=false,refusing=false,broken=false
    enum Reply {case ok, staleOnce, billing, changed, legacy, otherMember, ended, deleted, later}
    private static var nextReply=Reply.ok, replyCount=0
    static var replies:Int {lock.withLock{replyCount}}
    /// How the app asked for a session, in order: "open" by itself, "renew" for the session it has, "asked" for somebody who tapped or waits.
    static var ways:[String] {lock.withLock{came}}
    private static var came:[String]=[]
    static func reply(_ mode:Reply){lock.withLock{nextReply=mode;replyCount=0}}
    /// The purchase itself waits from here on, up to fifteen seconds.
    static func keepOrders(){lock.withLock{kept=true}}
    /// Our server says that the plan of this record does not run.
    static func refuse(){lock.withLock{refusing=true}}
    /// The purchase itself gets no useful answer.
    static func fail(_ yes:Bool){lock.withLock{broken=yes}}
    /// The question before a purchase waits from here on, up to ten seconds. After that our server says yes, or with `failing` nothing useful.
    static func hold(failing:Bool){lock.withLock{held=true;down=failing}}
    static func release(){lock.withLock{held=false;kept=false}}
    /// Our server's clock, that many seconds ahead of the phone's.
    static func clock(_ ahead:TimeInterval){lock.withLock{time=ahead}}
    private static var time:TimeInterval=0
    static func reset(){lock.withLock{time=0;sold=[];asked=0;denied=0;held=false;down=false;kept=false;refusing=false;broken=false;nextReply = .ok;replyCount=0;came=[]}}
    // Xcode sometimes starts numbering again at zero. Keep this diagnostic separate from
    // reset(), which a single test can use several times. It never filters an exchange.
    private static var past=Set<String>(),current=Set<String>()
    static func beginCase(){
        lock.withLock{past.formUnion(current);current.removeAll()}
    }
    private static func note(_ payload:[String:Any],plan:String){
        guard (payload["environment"] as? String)=="Xcode",
              let number=(payload["transactionId"] as? String) ?? (payload["transactionId"] as? NSNumber)?.stringValue,
              let date=payload["purchaseDate"] as? NSNumber else{return}
        let stamp=plan+"|"+number+"|"+date.stringValue
        let repeated=lock.withLock{() -> Bool in
            current.insert(stamp)
            return past.contains(stamp)
        }
        // Never print proofs, identifiers or cookies, even on a test phone.
        if repeated {print("PURCHASE STORE exchange matches a previous case by plan, test number and purchase time")}
    }
    static func install(){_=once}
    private static let once:Void={
        let name=NSSelectorFromString("ephemeralSessionConfiguration")
        guard let method=class_getClassMethod(URLSessionConfiguration.self,name) else{fatalError("no session to stand in for")}
        typealias Make=@convention(c) (AnyObject,Selector)->Unmanaged<URLSessionConfiguration>
        let make=unsafeBitCast(method_getImplementation(method),to:Make.self)
        let standIn:@convention(block) (AnyObject)->URLSessionConfiguration={type in
            let config=make(type,name).takeUnretainedValue()
            config.protocolClasses=[MemberServer.self]+(config.protocolClasses ?? [])
            return config
        }
        method_setImplementation(method,imp_implementationWithBlock(standIn))
    }()

    override class func canInit(with request:URLRequest)->Bool {request.url?.host==Site.memberRoot.host}
    override class func canonicalRequest(for request:URLRequest)->URLRequest {request}
    override func stopLoading(){}
    override func startLoading(){
        guard let url=request.url else{return}
        switch url.path {
        case "/auth/apple/status":
            Self.lock.withLock{Self.asked+=1}
            let end=Date().addingTimeInterval(10)
            while Self.lock.withLock({Self.held}),Date()<end {Thread.sleep(forTimeInterval:0.05)}
            if Self.lock.withLock({Self.down}) {answer(url,503,[:],[:]);return}
            let store=URLComponents(url:url,resolvingAgainstBaseURL:false)?.queryItems?.first{$0.name=="environment"}?.value ?? "Production"
            let form=DateFormatter()
            form.locale=Locale(identifier:"en_US_POSIX");form.timeZone=TimeZone(identifier:"GMT");form.dateFormat="EEE, dd MMM yyyy HH:mm:ss 'GMT'"
            let now=form.string(from:Date().addingTimeInterval(Self.lock.withLock{Self.time}))
            answer(url,200,["Content-Type":"application/json","Date":now],["ready":true,"environment":store])
        case "/auth/apple/purchase":
            let renewing=request.value(forHTTPHeaderField:"X-PropGrader-Renew")=="1"
            let session=request.value(forHTTPHeaderField:"Cookie"),opening=request.value(forHTTPHeaderField:"X-PropGrader-Open")
            Self.lock.withLock{Self.came.append(renewing ? "renew":opening != nil ? "open":"asked")}
            // Like the server: only this one value, and never together with a session.
            if let opening,opening != "1" || renewing || session != nil {answer(url,400,[:],[:]);return}
            if Self.lock.withLock({Self.broken}) {answer(url,503,[:],[:]);return}
            guard let order=received() else{answer(url,403,[:],["error":"not_entitled"]);return}
            let denied=Self.lock.withLock{() -> Bool in
                if Self.refusing {Self.denied+=1}
                return Self.refusing
            }
            if denied {answer(url,403,[:],["error":"not_entitled"]);return}
            if renewing ? session?.hasPrefix("cs2s=apple.test-") != true : session != nil {
                answer(url,400,[:],[:]);return
            }
            let mode=Self.lock.withLock{() -> Reply in
                Self.replyCount+=1
                let mode=Self.nextReply
                if mode == .staleOnce{Self.nextReply = .ok}
                return mode
            }
            if mode == .later{answer(url,429,["Retry-After":"600"],["error":"busy"]);return}
            if mode == .staleOnce{answer(url,403,[:],["error":"not_entitled"]);return}
            if mode == .billing{answer(url,403,[:],["error":"not_entitled","reason":"billing_retry"]);return}
            if mode == .ended{answer(url,403,[:],renewing ? ["error":"not_entitled","reason":"renewal_ended"]:["error":"not_entitled"]);return}
            // Whoever deleted the account data comes back only by a tap.
            if mode == .deleted,opening != nil{answer(url,403,[:],["error":"not_entitled","reason":"account_deleted"]);return}
            // Like the server, only a request that pins a previous member can
            // refuse a different original transaction. An unbound Restore succeeds.
            if mode == .changed || (mode == .otherMember && renewing){answer(url,409,[:],["error":"session_changed"]);return}
            Self.lock.withLock{Self.sold.append(order)}
            let end=Date().addingTimeInterval(15)
            while Self.lock.withLock({Self.kept}),Date()<end {Thread.sleep(forTimeInterval:0.05)}
            answer(url,200,["Content-Type":"application/json",
                            "Set-Cookie":"cs2s=apple.test-\(UUID().uuidString); Path=/; Max-Age=3600; Secure; HttpOnly"],renewing && mode != .legacy ? ["ok":true,"renewed":true] : ["ok":true])
        default:answer(url,404,[:],[:])
        }
    }
    private func answer(_ url:URL,_ code:Int,_ headers:[String:String],_ body:[String:Any]){
        let response=HTTPURLResponse(url:url,statusCode:code,httpVersion:"HTTP/1.1",headerFields:headers)!
        client?.urlProtocol(self,didReceive:response,cacheStoragePolicy:.notAllowed)
        client?.urlProtocol(self,didLoad:(try? JSONSerialization.data(withJSONObject:body)) ?? Data())
        client?.urlProtocolDidFinishLoading(self)
    }
    /// The purchase record as the app sent it: header.payload.signature.
    private func received()->Order? {
        var sent=request.httpBody ?? Data()
        if sent.isEmpty,let stream=request.httpBodyStream {
            stream.open()
            defer{stream.close()}
            var part=[UInt8](repeating:0,count:4096)
            while true {
                let n=stream.read(&part,maxLength:part.count)
                if n<=0{break}
                sent.append(contentsOf:part[0..<n])
            }
        }
        guard let body=try? JSONSerialization.jsonObject(with:sent) as? [String:String],let record=body["transaction"] else{return nil}
        let parts=record.split(separator:".")
        guard parts.count==3 else{return nil}
        var text=parts[1].replacingOccurrences(of:"-",with:"+").replacingOccurrences(of:"_",with:"/")
        while text.count%4 != 0{text+="="}
        guard let data=Data(base64Encoded:text),let payload=try? JSONSerialization.jsonObject(with:data) as? [String:Any],
              let plan=payload["productId"] as? String else{return nil}
        Self.note(payload,plan:plan)
        return Order(plan:plan,store:payload["environment"] as? String ?? "none")
    }
}

/// Our server's answer to the website's Sign out, which these tests never reach: the session is gone and a page comes. What the app makes of the
/// two navigations is its own delegate's work: everything else goes there.
@MainActor private final class SignOutServer:NSObject,WKNavigationDelegate {
    private let app:GraderSession
    private(set) var answered=false
    init(_ app:GraderSession){self.app=app}
    override func responds(to selector:Selector!)->Bool {super.responds(to:selector) || app.responds(to:selector)}
    override func forwardingTarget(for selector:Selector!)->Any? {app}
    func webView(_ w:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
        guard action.request.url==Site.memberRoot.appendingPathComponent("auth/logout") else{
            app.webView(w,decidePolicyFor:action,decisionHandler:decisionHandler)
            return
        }
        app.webView(w,decidePolicyFor:action){choice in
            decisionHandler(.cancel)
            guard choice == .allow else{return}
            Task{
                let cookies=w.configuration.websiteDataStore.httpCookieStore
                for cookie in await cookies.allCookies() where cookie.name=="cs2s" {await cookies.deleteCookie(cookie)}
                _=w.loadSimulatedRequest(URLRequest(url:Site.publicRoot),responseHTML:"<!doctype html><title>Signed out</title>")
                self.answered=true
            }
        }
    }
}
/// A list of plans that answers when the test says so.
private final class HeldList:@unchecked Sendable {
    private let lock=NSLock()
    private var asked=false,free=false
    var wasAsked:Bool {lock.withLock{asked}}
    func release(){lock.withLock{free=true}}
    func wait() async {
        lock.withLock{asked=true}
        while !lock.withLock({free}) {try? await Task.sleep(for:.milliseconds(20))}
    }
}

/// When Apple's sheet was asked for.
@MainActor private final class SheetTime {var at:Date?}

/// A list of plans that keeps its first questions waiting until the test lets them go, and answers every later one.
private final class SlowList:@unchecked Sendable {
    private let lock=NSLock()
    private let silent:Int
    private let answer:@Sendable (UInt64?) async -> SubscriptionAccess.Proof?
    private var asked=0,free=false
    init(silent:Int,_ answer:@escaping @Sendable (UInt64?) async -> SubscriptionAccess.Proof?) {
        self.silent=silent
        self.answer=answer
    }
    var questions:Int {lock.withLock{asked}}
    func release(){lock.withLock{free=true}}
    private func next()->Int {
        lock.lock()
        defer{lock.unlock()}
        asked+=1
        return asked
    }
    func ask(_ passed:UInt64?) async -> SubscriptionAccess.Proof? {
        if next()<=silent {
            while !lock.withLock({free}) {try? await Task.sleep(for:.milliseconds(100))}
        }
        return await answer(passed)
    }
}

/// Stands between Apple and the app: Apple's answer to a purchase comes when the test lets it, or never. Without `sells` nothing is sold either.
@MainActor private final class HeldSale {
    private(set) var asked=0,sold=0,ended=0
    private var free=false
    private let sells:Bool
    var fault:Error?                         // the answer in place of Apple's own
    init(sells:Bool){self.sells=sells}
    func release(){free=true}
    func install() {
        SubscriptionAccess.sale={[self] real in
            asked+=1
            defer{ended+=1}
            var answer=Product.PurchaseResult.userCancelled
            if sells {
                answer=try await real()
                sold+=1
            }
            while !free {try? await Task.sleep(for:.milliseconds(50))}
            if let fault{throw fault}
            return answer
        }
    }
}

/// What the phone's list answered in this case, in order: "plan" or "empty". A question still without an answer reads "silent".
private final class ListLog:@unchecked Sendable {
    static let shared=ListLog()
    private let lock=NSLock()
    private var answers=[String](),run=0
    func clear(){lock.withLock{answers=[];run+=1}}
    func asked()->[Int] {
        lock.withLock{() -> [Int] in
            answers.append("silent")
            return [run,answers.count-1]
        }
    }
    func heard(_ question:[Int],_ word:String){lock.withLock{if question[0]==run{answers[question[1]]=word}}}
    /// The last twenty, and how many there were.
    var words:String {lock.withLock{"\(answers.count) \(Array(answers.suffix(20)))"}}
}

/// Time only the three StoreKit reads the real purchase already makes.
/// A read can finish after the sale callback. Each round owns a separate log.
private final class SheetRecordTimes:@unchecked Sendable {
    private let lock=NSLock()
    private let origin=ProcessInfo.processInfo.systemUptime
    private var samples=[Int:(start:TimeInterval,end:TimeInterval?)]()
    private func elapsed()->TimeInterval {ProcessInfo.processInfo.systemUptime-origin}
    func timed(_ records:[SubscriptionAccess.Record])->[SubscriptionAccess.Record] {
        records.enumerated().map{index,read in
            let measured:SubscriptionAccess.Record={[self] in
                let start=elapsed()
                lock.withLock{samples[index]=(start,nil)}
                let answer=await read()
                let end=elapsed()
                lock.withLock{samples[index]=(start,end)}
                return answer
            }
            return measured
        }
    }
    func summary()->String {
        // SubscriptionAccess.kept enumerates latest(for:) in plan order, then unfinished.
        let labels=AccessPlan.allCases.map{$0.rawValue}+["unfinished"]
        let snapshot=lock.withLock{samples}
        let now=elapsed()
        func ms(_ value:TimeInterval)->Int {Int((value*1000).rounded())}
        return labels.enumerated().map{index,label in
            guard let read=snapshot[index] else{return "\(label)=not-started"}
            let start="\(label) start_ms=\(ms(read.start))"
            guard let end=read.end else{return "\(start) pending_ms>=\(ms(now-read.start))"}
            return "\(start) duration_ms=\(ms(end-read.start)) end_ms=\(ms(end))"
        }.joined(separator:" | ")
    }
}

@MainActor final class PurchaseTests:XCTestCase {
    private struct TooSlow:Error {let what:String}
    private static let monthly=AccessPlan.monthly.product,yearly=AccessPlan.yearly.product
    private static var offTheBoard:WKContentRuleList?
    private static var pageAtLook:[URL?]=[]
    private static var leftOut=true          // the phone's list leaves the plan out: see leavesPlanOut()
    private static weak var launched:GraderSession?
    private var starting:Task<Void,Never>?   // the start of a launch
    private var watching:AnyCancellable?
    private var places:[String]=[]           // the address every new browser of the session was sent to
    private var looked=false
    private var heldSale:HeldSale?
    private var store:SKTestSession!
    private static var answered=false        // the test store has answered in this run of the app
    private var over=false                   // XCTest has begun to tidy up. After a failed check an async case still runs on, beside that.
    private var session:GraderSession!
    private var page:WKWebView!
    private var access:SubscriptionAccess {session.subscriptions}

    // ---- the cases

    func testBuyMonthlyFromThePage() async throws {
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm","opening"])
        XCTAssertEqual(MemberServer.questions,1)
        XCTAssertEqual(bought,1)
        try await until("Apple hears that the plan was delivered"){await Self.unfinished()==0}
    }
    func testBuyYearlyFromOurOwnSheet() async throws {
        let before=session.revision
        try await sheet(.yearly)
        await access.buy()
        try await board(Self.yearly,after:before)
        XCTAssertNil(access.issue)
        XCTAssertEqual(bought,1)
        try await until("Apple hears that the plan was delivered"){await Self.unfinished()==0}
    }
    func testCancelOnThePageIsToldAsCancelledAndTheNextTapBuys() async throws {
        try await withCancelledPurchase("testCancelOnThePageIsToldAsCancelledAndTheNextTapBuys") { _ in
            try await tap(.monthly)
            try await over("cancelled")
            XCTAssertTrue(MemberServer.orders.isEmpty)
        }
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
        XCTAssertEqual(MemberServer.orders.count,1)
    }
    func testCancelOnOurOwnSheetHasWordsAndLeavesBothButtons() async throws {
        try await withCancelledPurchase("testCancelOnOurOwnSheetHasWordsAndLeavesBothButtons") { real in
            try await sheet(.monthly)
            await access.buy()
            XCTAssertEqual(access.issue,.closed)
            XCTAssertTrue(session.showPlans && !access.busy && !access.loadingPlans && !access.purchased)
            XCTAssertEqual(access.products.count,2)
            // Restore, closed at Apple's sign-in: not silent either.
            if real {try await store.setSimulatedError(.generic(.userCancelled),forAPI:.appStoreSync)}
            else {SubscriptionAccess.syncPurchases={throw StoreKitError.userCancelled}}
            await access.restore()
            XCTAssertEqual(access.issue,.restoreClosed)
            XCTAssertTrue(session.showPlans && access.needsRestore && !access.busy && MemberServer.orders.isEmpty)
        }
        // A tap left over from the old Subscribe button cannot start a new purchase.
        let before=session.revision
        await access.buy()
        XCTAssertEqual(bought,0)
        XCTAssertEqual(access.issue,.restoreClosed)
        XCTAssertTrue(MemberServer.orders.isEmpty)
        await access.restore()
        XCTAssertEqual(access.issue,.missing)
        XCTAssertFalse(access.needsRestore)
        await access.buy()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
        XCTAssertEqual(MemberServer.orders.count,1)
    }
    func testInterruptedPurchaseThatFinishesLaterOpensTheBoard() async throws {
        let original=session.revision
        store.interruptedPurchasesEnabled=true
        defer{store.interruptedPurchasesEnabled=false}
        try await tap(.monthly)
        try await until("words at the end, or a store that did not interrupt"){
            let last=await self.heard().last ?? ""
            return !self.access.busy && (last=="opening" || last=="cancelled" || last.hasPrefix("failed: ") || last.hasPrefix("pending: "))
        }
        // On some simulators a valid proof arrives immediately, before SKTestSession
        // lists the purchase. Verify the board, session and single delivery before
        // reporting that the delayed transaction could not be simulated here.
        if await heard().last=="opening" {
            store.interruptedPurchasesEnabled=false
            try await board(Self.monthly,after:original)
            XCTAssertEqual(MemberServer.orders.count,1)
            XCTAssertEqual(MemberServer.questions,1)
            try await until("verified completed purchase"){await Self.unfinished()==0}
            throw XCTSkip("the test store delivered immediately instead of interrupting")
        }
        try await over(nil)
        XCTAssertTrue(MemberServer.orders.isEmpty)
        store.interruptedPurchasesEnabled=false
        let before=session.revision
        let waiting=try XCTUnwrap(store.allTransactions().last)
        try store.resolveIssueForTransaction(identifier:waiting.identifier)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testAskToBuyApprovedAfterTheAppWasClosed() async throws {
        store.askToBuyEnabled=true
        try await tap(.yearly)
        try await over("pending: "+AccessIssue.pending.words(paid:false))
        XCTAssertTrue(MemberServer.orders.isEmpty)
        launchAgain()
        let before=session.revision
        let waiting=try XCTUnwrap(store.allTransactions().last)
        try store.approveAskToBuyTransaction(identifier:waiting.identifier)
        try await board(Self.yearly,after:before)
        XCTAssertEqual(bought,1)
    }
    /// The same without Apple's notice of the sale: the look the app takes at the end of its start.
    func testAskToBuyApprovedWhileTheAppWasClosedWithoutANotice() async throws {
        let waiting=try await askToBuy(.monthly)
        session.subscriptions=SubscriptionAccess(owner:session)
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the approval"){self.bought==1}
        try await Task.sleep(for:.seconds(1))
        XCTAssertTrue(MemberServer.orders.isEmpty)
        let before=session.revision
        await access.collect()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testShortcutCollectsAnApprovedOrderBeforeShowingLogin() async throws {
        let waiting=try await askToBuy(.monthly)
        session.subscriptions=SubscriptionAccess(owner:session)
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the verified approval"){
            let list=SubscriptionAccess.listed
            let confirmed:Bool?=await within(6){await list(nil) != nil}
            return confirmed==true
        }
        let before=session.revision
        await session.quickAction("picks")
        XCTAssertFalse(session.signingIn)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testSharedLineLaunchWithAnApprovedOrderUsesRestoreOnFailure() async throws {
        let waiting=try await askToBuy(.monthly)
        session.subscriptions=SubscriptionAccess(owner:session)
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the verified approval"){
            let list=SubscriptionAccess.listed
            let confirmed:Bool?=await within(6){await list(nil) != nil}
            return confirmed==true
        }
        MemberServer.fail(true)
        let line=try XCTUnwrap(Site.shareURL(["nba","player","points","full_game","prizepicks","11.5"]))
        let handled=await access.collectBeforeLogin(line)
        XCTAssertTrue(handled && session.showPlans && !session.signingIn)
        XCTAssertEqual(access.issue,.delivery)
        XCTAssertTrue(access.needsRestore)
        MemberServer.fail(false)
        let before=session.revision
        await access.restore()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testAskToBuyApprovedAfterTheSignInWasOnlyOpened() async throws {
        let waiting=try await askToBuy(.yearly)
        try await openSignIn()
        session.cancelLogin()
        let before=session.revision
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await board(Self.yearly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testAskToBuyApprovedWhileTheSignInIsOpen() async throws {
        let waiting=try await askToBuy(.monthly)
        try await openSignIn()
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await Task.sleep(for:.seconds(3))
        XCTAssertTrue(session.signingIn && MemberServer.orders.isEmpty,"nothing opens over the sign-in")
        let before=session.revision
        session.cancelLogin()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testAskToBuyApprovedAfterAWhopMemberSignedIn() async throws {
        let waiting=try await askToBuy(.monthly)
        try await openSignIn()
        let answer=["Set-Cookie":"cs2s=user_test.member; Path=/; Max-Age=3600; Secure; HttpOnly"]
        let member=try XCTUnwrap(HTTPCookie.cookies(withResponseHeaderFields:answer,for:Site.memberRoot).first)
        await session.web.configuration.websiteDataStore.httpCookieStore.setCookie(member)
        session.cancelLogin()
        try await until("the purchase is no longer waited for"){!UserDefaults.standard.bool(forKey:"pg.apple.awaiting")}
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await Task.sleep(for:.seconds(3))
        let now=await session.memberCookie()
        XCTAssertEqual(now?.value,member.value)
        XCTAssertTrue(MemberServer.orders.isEmpty && !session.showPlans)
    }
    private func putDifferentAppleSession() async throws ->String {
        let headers=["Set-Cookie":"cs2s=apple.test-other; Path=/; Max-Age=3600; Secure; HttpOnly"]
        let other=try XCTUnwrap(HTTPCookie.cookies(withResponseHeaderFields:headers,for:Site.memberRoot).first)
        await session.web.configuration.websiteDataStore.httpCookieStore.setCookie(other)
        let active=await session.memberCookie()
        XCTAssertEqual(active?.value,other.value)
        return other.value
    }
    func testLateApprovalCannotReplaceAnExistingAppleMember() async throws {
        try await boughtBefore(.monthly)
        let other=try await putDifferentAppleSession()
        UserDefaults.standard.set(true,forKey:"pg.apple.awaiting")
        MemberServer.reply(.otherMember)
        let before=session.revision
        await access.collect(quiet:true)
        let active=await session.memberCookie()
        XCTAssertEqual(active?.value,other)
        XCTAssertEqual(session.revision,before)
        XCTAssertEqual(MemberServer.replies,1)
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(access.issue,.conflict)
    }
    func testStoreNoticeCannotReplaceAnExistingAppleMember() async throws {
        let waiting=try await askToBuy(.monthly)
        let other=try await putDifferentAppleSession()
        MemberServer.reply(.otherMember)
        let before=session.revision
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the approval was checked"){MemberServer.replies>0 && !self.access.busy}
        let active=await session.memberCookie()
        XCTAssertEqual(active?.value,other)
        XCTAssertEqual(session.revision,before)
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(access.issue,.conflict)
    }
    func testNewSessionDuringAutomaticDeliveryWins() async throws {
        try await boughtBefore(.monthly)
        UserDefaults.standard.set(true,forKey:"pg.apple.awaiting")
        MemberServer.keepOrders()
        defer{MemberServer.release()}
        let before=session.revision
        let exchange=Task{await self.access.collect(quiet:true)}
        try await until("the delayed delivery began"){MemberServer.orders.count==1}
        let other=try await putDifferentAppleSession()
        MemberServer.release()
        await exchange.value
        let active=await session.memberCookie()
        XCTAssertEqual(active?.value,other)
        XCTAssertEqual(session.revision,before)
        XCTAssertEqual(access.issue,.conflict)
        XCTAssertEqual(bought,1)
    }
    func testAskToBuyApprovedDuringAnotherAttemptThatFails() async throws {
        try await approvedDuringAnotherAttempt(for:.monthly,failing:true)
    }
    func testAskToBuyApprovedDuringAnotherAttemptIsNotSoldTwice() async throws {
        try await approvedDuringAnotherAttempt(for:.yearly,failing:false)
    }
    /// A slow phone: Apple's list never answers, only its notice of the approval comes.
    func testAskToBuyApprovedDuringAnotherAttemptWhileTheListIsSilent() async throws {
        try await approvedDuringAnotherAttempt(for:.yearly,failing:false,silent:true)
    }
    private func approvedDuringAnotherAttempt(for other:AccessPlan,failing:Bool,silent:Bool=false) async throws {
        let waiting=try await askToBuy(.monthly)
        store.askToBuyEnabled=false
        if silent{appleIsSilent()}
        MemberServer.hold(failing:failing)
        let before=session.revision
        try await tap(other)
        try await until("the question to our server"){MemberServer.questions==2}
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the approval"){self.bought==1}
        try await Task.sleep(for:.seconds(1))
        XCTAssertTrue(access.busy && MemberServer.orders.isEmpty)
        MemberServer.release()
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertEqual(said,["checking","opening"],"no fault, and Apple's sheet is not opened a second time")
        XCTAssertEqual(bought,1)
    }
    /// What opening the sign-in does first, a moment after Apple's sheet was asked for: the attempt is over here before Apple says yes.
    func testAppleSaysYesAfterTheAttemptWasOver() async throws {
        let before=session.revision
        let stop=Task{
            while !UserDefaults.standard.bool(forKey:"pg.apple.awaiting") {try await Task.sleep(for:.milliseconds(1))}
            self.access.stop()
        }
        defer{stop.cancel()}
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertTrue(said.starts(with:["checking","confirm"]) && !said.contains("cancelled"),"\(said)")
        // On older runtimes the StoreKit testing ledger can lag the verified
        // transaction that already opened the board. Still require exactly one.
        try await until("the completed sale in the test store"){self.bought>0}
        XCTAssertEqual(bought,1)
    }
    func testTourCanWithdrawItsTapBeforeThePriceCheck() async throws {
        let ready=await js("""
            const before=window.pgPurchase;
            window.pgPurchase=function(m){before(m);return false};
            return String(window.pgPurchaseAck===1);
            """)
        XCTAssertEqual(ready,"true")
        try await tap(.monthly)
        try await until("checking was withdrawn"){await self.heard()==["checking"] && !self.access.busy}
        XCTAssertFalse(session.showPlans || access.purchased)
        XCTAssertEqual(MemberServer.questions,0)
        XCTAssertEqual(bought,0)
    }
    func testBackInTourBeforeConfirmationStopsOnlyThatSale() async throws {
        MemberServer.hold(failing:false)
        defer{MemberServer.release()}
        try await tap(.monthly)
        try await until("the offer is being checked"){MemberServer.questions==1}
        // The tour changes steps without navigating to another document.
        _=await js("""
            const before=window.pgPurchase;
            window.pgPurchase=function(m){before(m);return m.state!=='confirm'};
            return 'ok';
            """)
        MemberServer.release()
        try await until("back stopped the purchase"){!self.access.busy}
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm","cancelled"])
        XCTAssertFalse(session.showPlans || access.purchased)
        XCTAssertFalse(UserDefaults.standard.bool(forKey:"pg.apple.awaiting"))
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(bought,0)
        _=await js("window.pgPurchase=function(m){window.said.push(m.state)};return 'ok'")
        let before=session.revision
        try await tap(.yearly)
        try await board(Self.yearly,after:before)
        try await until("one deliberate retry in the store"){self.bought>0}
        XCTAssertEqual(bought,1)
    }
    func testBusyTapCannotChangeThePlanUnderConfirmation() async throws {
        MemberServer.hold(failing:false)
        defer{MemberServer.release()}
        _=await js("""
            window.buyTest=function(id,plan){
                window.webkit.messageHandlers.pgPurchase.postMessage({action:'subscribe',plan:plan,attempt:id});
            };
            window.pgPurchase=function(m){
                window.said.push(m.attempt+' '+m.state);
                return m.state!=='confirm' || m.attempt==='tour-2';
            };
            return 'ok';
            """)
        session.noteGesture()
        _=await js("window.buyTest('tour-1','monthly');return 'ok'")
        try await until("checking the first request"){MemberServer.questions==1}
        session.noteGesture()
        _=await js("window.buyTest('tour-2','yearly');return 'ok'")
        try await until("the busy tap was released") {
            await self.heard().contains("tour-2 cancelled")
        }
        MemberServer.release()
        try await until("the old confirmation was declined"){!self.access.busy}
        let said=await heard()
        XCTAssertEqual(said,["tour-1 checking","tour-2 cancelled","tour-1 confirm","tour-1 cancelled"])
        XCTAssertEqual(MemberServer.questions,1)
        XCTAssertFalse(session.showPlans || access.purchased)
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(bought,0)
    }
    func testLegacyPageWithoutAListenerStillGetsTheNativePlans() async throws {
        _=await js("delete window.pgPurchase;return 'ok'")
        try await tap(.monthly)
        try await until("the native fallback after a missing page listener"){
            self.session.showPlans && self.access.products.count==2 && !self.access.busy
        }
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(bought,0)
    }
    func testReadyAfterLeavingThePageDoesNotBeginASale() async throws {
        MemberServer.hold(failing:false)
        defer{MemberServer.release()}
        try await tap(.monthly)
        try await until("the purchase readiness check"){MemberServer.questions==1}
        try await anotherPage()
        XCTAssertTrue(access.busy)
        MemberServer.release()
        try await until("the old page's attempt ended"){!self.access.busy}
        XCTAssertFalse(session.showPlans || access.purchased)
        XCTAssertFalse(UserDefaults.standard.bool(forKey:"pg.apple.awaiting"))
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(bought,0)
    }
    func testMembershipArrivesBeforeAppleConfirmation() async throws {
        MemberServer.hold(failing:false)
        defer{MemberServer.release()}
        try await tap(.monthly)
        try await until("the purchase readiness check"){MemberServer.questions==1}
        let other=try await putDifferentAppleSession()
        MemberServer.release()
        try await until("the membership was checked again"){!self.access.busy}
        let active=await session.memberCookie()
        XCTAssertEqual(active?.value,other)
        XCTAssertEqual(access.issue,.conflict)
        XCTAssertFalse(session.showPlans || access.purchased)
        XCTAssertFalse(UserDefaults.standard.bool(forKey:"pg.apple.awaiting"))
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(bought,0)
    }
    func testAPageLoadedAnewDuringAnAttemptHearsTheEnd() async throws {
        MemberServer.hold(failing:true)
        try await tap(.monthly)
        try await until("the question to our server"){MemberServer.questions==1}
        try await signedOutPage()
        XCTAssertTrue(access.busy,"the new page came in time")
        await post(.monthly)
        try await until("an answer to the new page"){await self.heard()==["checking"]}
        MemberServer.release()
        try await over("failed: "+AccessIssue.unreachable.words(paid:false))
        XCTAssertFalse(session.showPlans)
        XCTAssertEqual(MemberServer.questions,1)
        XCTAssertEqual(bought,0)
    }
    func testEveryStoreErrorHasItsOwnWords() async throws {
        try await needsSimulatedErrors()
        let faults:[(SKTestFailures.Purchase,AccessIssue?)]=[(.generic(.networkError(URLError(.notConnectedToInternet))),.offline),
            (.purchase(.purchaseNotAllowed),.notAllowed),(.purchase(.productUnavailable),.notSold),(.generic(.unknown),nil)]
        for (fault,issue) in faults {
            try await store.setSimulatedError(fault,forAPI:.purchase)
            try await tap(.monthly)
            try await over(issue.map{"failed: "+$0.words(paid:false)})
            if issue==nil {
                let last=await heard().last ?? ""
                XCTAssertTrue(last.hasPrefix("failed: Apple hasn’t confirmed a payment (code "),last)
            }
        }
        XCTAssertTrue(MemberServer.orders.isEmpty)
        storeSellsAgain()
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
    }
    func testRestoreOpensThePlanThisAccountHas() async throws {
        try await boughtBefore(.monthly)
        let before=session.revision
        session.appleAction("restore")
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testRestoreRetriesAfterOneRejectedProofWithoutAnotherPurchase() async throws {
        try await boughtBefore(.monthly)
        MemberServer.reply(.staleOnce)
        let before=session.revision
        session.appleAction("restore")
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
        XCTAssertEqual(MemberServer.replies,2,"One refusal, one recovery after Apple sync")
    }
    func testBillingRetryDuringRestoreNeverOffersAnotherPurchase() async throws {
        try await boughtBefore(.monthly)
        MemberServer.reply(.billing)
        session.appleAction("restore")
        try await until("a billing problem"){self.access.issue != nil && !self.access.busy}
        XCTAssertEqual(access.issue,.billing)
        XCTAssertEqual(MemberServer.replies,1)
        XCTAssertEqual(bought,1)
        XCTAssertFalse(access.purchased)
    }
    func testSilentRenewalRequiresSameMemberAndServerAcknowledgement() async throws {
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        let initial=await session.memberCookie()
        XCTAssertNotNil(initial)
        let revision=session.revision
        for mode in [MemberServer.Reply.changed,.legacy] {
            MemberServer.reply(mode)
            await access.refresh(force:true)
            let current=await session.memberCookie()
            XCTAssertTrue(current?.value==initial?.value)
            XCTAssertEqual(session.revision,revision)
        }
        MemberServer.reply(.ok)
        await access.refresh(force:true)
        let renewed=await session.memberCookie()
        XCTAssertTrue(renewed != nil && renewed?.value != initial?.value)
        XCTAssertEqual(session.revision,revision)
        XCTAssertEqual(bought,1)
    }
    /// Delay a *successful* response for the original account until another sign-in owns the phone.
    /// The logout hook cancels SubscriptionAccess, and the site clears and replaces its HTTP-only cookie.
    /// Drive those effects locally. No real sign-in or logout request leaves the test.
    func testInFlightRenewalCannotUndoSignOutAndImmediateSignIn() async throws {
        try await assertRenewalRespectsReplacement(cancelOnLogout:true)
    }
    /// A web session can change even when no native operation changed. Require the exact original cookie as well.
    func testInFlightRenewalCannotSwapAnotherAppleMembersCookie() async throws {
        try await assertRenewalRespectsReplacement(cancelOnLogout:false)
    }
    private func assertRenewalRespectsReplacement(cancelOnLogout:Bool) async throws {
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        let first=await session.memberCookie()
        let old=try XCTUnwrap(first)
        let source=access.operation
        let revision=session.revision
        let count=MemberServer.orders.count
        MemberServer.keepOrders()
        defer{MemberServer.release()}
        var returned=false
        let pending=Task { @MainActor in
            await self.access.refresh(force:true)
            returned=true
        }
        try await until("the original renewal is in flight"){MemberServer.orders.count==count+1}
        let store=session.web.configuration.websiteDataStore.httpCookieStore
        if cancelOnLogout {
            access.cancel()
            XCTAssertNotEqual(access.operation,source)
            await store.deleteCookie(old)
            let gone=await session.memberCookie()
            XCTAssertNil(gone)
            XCTAssertFalse(UserDefaults.standard.bool(forKey:"pg.apple.awaiting"))
        } else {
            XCTAssertEqual(access.operation,source)
        }
        let header=["Set-Cookie":"cs2s=apple.test-next-\(UUID().uuidString); Path=/; Max-Age=3600; Secure; HttpOnly"]
        let replacement=try XCTUnwrap(HTTPCookie.cookies(withResponseHeaderFields:header,for:Site.memberRoot).first)
        await store.setCookie(replacement)
        let installed=await session.memberCookie()
        XCTAssertEqual(installed?.value,replacement.value)
        XCTAssertFalse(returned,"The prior renewal must still be waiting when the second account signs in")
        MemberServer.release()
        await pending.value
        let finalCookie=await session.memberCookie()
        XCTAssertEqual(finalCookie?.value,replacement.value)
        XCTAssertEqual(session.revision,revision)
        XCTAssertFalse(session.showPlans)
        XCTAssertEqual(MemberServer.orders.count,count+1)
        XCTAssertEqual(bought,1)
    }
    func testRestoreWithoutAPlanSaysSo() async throws {
        session.appleAction("restore")
        try await until("an answer to Restore"){self.access.issue != nil && !self.access.busy}
        XCTAssertEqual(access.issue,.missing)
        XCTAssertTrue(session.showPlans && MemberServer.orders.isEmpty)
    }
    func testAnotherTapAfterAPurchaseDoesNotBuyAgain() async throws {
        try await boughtBefore(.monthly)
        for plan in [AccessPlan.monthly,.yearly] {
            let before=session.revision
            try await tap(plan)
            try await board(Self.monthly,after:before)
            let said=await heard()
            XCTAssertEqual(said,["checking","opening"],"Apple's sheet is not opened a second time")
            try await signedOutPage()
        }
        XCTAssertEqual(bought,1)
    }
    // ---- Apple's list leaves out the plan that runs, or never answers (iOS 18.6, December 27). Its other records still name it.

    /// Both lists come back without the plan. `named`: the other records, as they are or as the case wants them.
    private func listsAreEmpty(_ named:(@Sendable () async -> SubscriptionAccess.Proof?)?=nil){
        SubscriptionAccess.entitlement=Self.noted{_ in nil}
        SubscriptionAccess.statuses={_ in []}
        if let named{SubscriptionAccess.records={_ in [named]}}
    }
    /// The plan of this case, once Apple's own list names it.
    private func proof() async throws -> SubscriptionAccess.Proof {
        var known:SubscriptionAccess.Proof?
        try await until("the plan in Apple's list"){
            let list=SubscriptionAccess.listed
            known=await within(6){await list(nil)}
            return known != nil
        }
        return try XCTUnwrap(known)
    }
    private func ownsAlready() async throws {
        for plan in [AccessPlan.monthly,.yearly] {
            let before=session.revision
            try await tap(plan)
            try await board(Self.monthly,after:before)
            let said=await heard()
            XCTAssertEqual(said,["checking","opening"],"Apple's sheet stays shut, and nothing is sold")
            try await signedOutPage()
        }
        XCTAssertEqual(bought,1)
    }
    func testAnEmptyListDoesNotOpenApplesSheetAgain() async throws {
        try await boughtBefore(.monthly)
        let known=try await proof()
        listsAreEmpty{known}
        try await ownsAlready()
    }
    func testASilentListDoesNotOpenApplesSheetAgain() async throws {
        try await boughtBefore(.monthly)
        let known=try await proof()
        listsAreEmpty{known}
        appleIsSilent()
        try await ownsAlready()
    }
    /// With Apple's own records, not with ones of the case.
    func testApplesOtherRecordsNameThePlan() async throws {
        try await boughtBefore(.monthly)
        try await until("a record of the sale"){
            for record in SubscriptionAccess.records(nil) {
                let named:Bool?=await within(6){await record() != nil}
                if named==true{return true}
            }
            return false
        }
        listsAreEmpty()
        try await ownsAlready()
    }
    /// Somebody without a plan pays as before, at most a second later, also if the other records never answer.
    func testSilentRecordsDoNotHoldUpANewBuyer() async throws {
        listsAreEmpty{
            try? await Task.sleep(for:.seconds(3600))
            return nil
        }
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm","opening"])
        XCTAssertEqual(bought,1)
    }
    /// Seconds from the tap to Apple's sheet, which is closed at once.
    private func sheetDelay(_ records:@escaping @Sendable (UInt64?) -> [SubscriptionAccess.Record]) async throws -> Double {
        let sheet=SheetTime()
        SubscriptionAccess.records=records
        SubscriptionAccess.sale={_ in
            sheet.at=Date()
            return .userCancelled
        }
        let start=Date()
        try await tap(.monthly)
        try await over("cancelled")
        return try XCTUnwrap(sheet.at).timeIntervalSince(start)
    }
    /// Measured, not only by order: records that all say "no plan" add no wait for a new buyer. One that never answers adds a second at most.
    func testANewBuyersSheetComesWithoutAnAddedWait() async throws {
        // The list and status responses are deliberately empty here. Keep the
        // list log but never ask StoreKit four extra questions for each empty
        // answer. Those diagnostic reads compete with the records we time.
        SubscriptionAccess.entitlement={_ in
            let question=ListLog.shared.asked()
            ListLog.shared.heard(question,"empty")
            return nil
        }
        SubscriptionAccess.statuses={_ in []}
        var without=[Double](),none=[Double](),real=[Double](),silent=[Double]()
        let kept=SubscriptionAccess.kept
        var traces=[SheetRecordTimes]()
        for _ in 0..<5 {
            without.append(try await sheetDelay{_ in []})          // nothing to wait for
            none.append(try await sheetDelay{_ in [{nil},{nil},{nil}]})
            let trace=SheetRecordTimes()
            real.append(try await sheetDelay{passed in trace.timed(kept(passed))})
            traces.append(trace)
            silent.append(try await sheetDelay{_ in [{
                try? await Task.sleep(for:.seconds(3600))
                return nil
            }]})
        }
        func middle(_ all:[Double])->Double {all.sorted()[2]}
        let usual=middle(without)
        func list(_ all:[Double])->String {all.map{String(format:"%.3f",$0)}.joined(separator:" ")}
        print("PURCHASE WAIT iOS \(UIDevice.current.systemVersion) tap to sheet: no records \(list(without)) | all say none \(list(none)) | Apple's own \(list(real)) | silent \(list(silent))")
        for (i,trace) in traces.enumerated() {
            print("PURCHASE READ round=\(i+1) sale_ms=\(Int((real[i]*1000).rounded())) | \(trace.summary())")
        }
        // A wait by mistake would be the whole second. The older simulators are too slow for a finer limit.
        XCTAssertLessThan(middle(none)-usual,Self.patience>100 ? 0.3:0.1,"all have answered: nothing to wait for")
        XCTAssertLessThan(middle(real)-usual,0.5,"Apple's own records of somebody without a plan")
        XCTAssertLessThan(middle(silent)-usual,1.2,"a second at most")
        XCTAssertEqual(bought,0)
    }
    /// A record our server has turned down does not stand in the way of a new sale.
    func testARecordOurServerTurnedDownIsNotUsedAgain() async throws {
        try await needsSimulatedErrors()        // the same stores do not answer a purchase of a running plan
        try await boughtBefore(.monthly)
        let known=try await proof()
        listsAreEmpty{known}
        MemberServer.refuse()
        try await tap(.monthly)
        try await over(nil)
        let first=await heard()
        XCTAssertFalse(first.contains("confirm") || first.contains("opening"),"\(first)")
        try await tap(.monthly)
        try await over(nil)
        let second=await heard()
        XCTAssertTrue(second.contains("confirm"),"\(second)")
    }
    private func soldUnreadable(){
        SubscriptionAccess.sale={ask in
            let answer=try await ask()
            guard case .success(.verified(let t))=answer else{return answer}
            return .success(.unverified(t,.invalidSignature))
        }
    }
    /// Apple sold it, and the phone could not check the record that came with the sale: "couldn't be checked" was the end of it.
    func testASaleWhoseRecordCannotBeReadOpensTheBoard() async throws {
        soldUnreadable()
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertFalse(said.contains{$0.hasPrefix("failed")},"\(said)")
        XCTAssertEqual(bought,1)
    }
    /// Nothing names the sale: nobody is told that it runs, and nobody that nothing was bought.
    func testASaleNobodyCanReadIsNotCalledSubscribed() async throws {
        soldUnreadable()
        listsAreEmpty{nil}
        try await tap(.monthly)
        try await until("an end"){await self.heard().last.map{$0.hasPrefix("failed") || $0=="opening"} ?? false}
        let said=await heard()
        // Apple's own notice of the sale can be faster than that. Then the board opens, which is right.
        XCTAssertTrue(said.last=="opening" || said.last=="failed: "+AccessIssue.verification.words(paid:false),"\(said)")
        XCTAssertEqual(bought,1)
    }
    /// The app's own look at a start and at a return does not use the other records: whoever deleted the account comes back only by a tap.
    func testNothingOpensByItselfFromTheOtherRecords() async throws {
        try await boughtBefore(.monthly)
        let known=try await proof(),asked=HeldList()
        listsAreEmpty{
            asked.release();await asked.wait()          // only notes that it was asked
            return known
        }
        MemberServer.reply(.deleted)
        SubscriptionAccess.pauses=[1,1]
        try await launch()
        await starting?.value
        await session.returned()
        try await Task.sleep(for:.seconds(4))
        XCTAssertFalse(asked.wasAsked)
        XCTAssertTrue(MemberServer.ways.isEmpty)
        try await nothingOpened()
    }
    /// Apple's own records, asked until none of them names a plan that counts. Then a tap on Restore opens nothing and asks our server nothing.
    private func noRecordOpens() async throws {
        try await until("no record that counts"){
            for record in SubscriptionAccess.kept(nil) {
                let named:Bool?=await within(6){await record() != nil}
                guard named==false else{return false}
            }
            return true
        }
        listsAreEmpty()
        SubscriptionAccess.syncPurchases={}
        MemberServer.reset()
        await access.restore()               // waited for, so an answer from before cannot pass for this one
        XCTAssertEqual(access.issue,.missing)
        XCTAssertTrue(MemberServer.ways.isEmpty)
        let member=await session.memberCookie()
        XCTAssertNil(member)
    }
    func testARefundedPlanStaysClosed() async throws {
        try await boughtBefore(.monthly)
        try store.refundTransaction(identifier:try XCTUnwrap(store.allTransactions().last).identifier)
        try await noRecordOpens()
    }
    func testAnExpiredPlanStaysClosed() async throws {
        try await boughtBefore(.monthly)
        try store.expireSubscription(productIdentifier:Self.monthly)
        try await noRecordOpens()
    }
    func testAPlanThatWaitsForAFamilysYesStaysClosed() async throws {
        _=try await askToBuy(.monthly)
        try await noRecordOpens()
        XCTAssertEqual(bought,0)
    }
    func testRestoreWithAnEmptyListOpensWithoutApplesSignIn() async throws {
        try await boughtBefore(.monthly)
        let known=try await proof()
        listsAreEmpty{known}
        noAppleSignIn()
        let before=session.revision
        session.appleAction("restore")
        try await board(Self.monthly,after:before)
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertEqual(bought,1)
    }
    /// All of Apple's records on the phone are blank and somebody with a running plan taps the other one: Apple's sheet comes up, and what it sells is a change of
    /// plan. As in the App Store, monthly is level 1 and yearly level 2: monthly to yearly starts at the next renewal, yearly to monthly at once.
    private func changes(from old:AccessPlan,to new:AccessPlan) async throws {
        try await boughtBefore(old)
        SubscriptionAccess.entitlement=Self.noted{_ in nil}
        SubscriptionAccess.statuses={_ in []}
        SubscriptionAccess.records={_ in []}
        try await tap(new)
        try await until("the end of the change"){
            let last=await self.heard().last ?? ""
            return (last=="opening" || last=="cancelled" || last.hasPrefix("failed") || last.hasPrefix("pending")) && !self.access.busy
        }
        let said=await heard()
        let sales=store.allTransactions().map{"\($0.productIdentifier.split(separator:".").last ?? "?") state \($0.state.rawValue)"}
        print("PURCHASE CHANGE iOS \(UIDevice.current.systemVersion) \(old.rawValue) to \(new.rawValue): page \(said), our server got \(MemberServer.orders.map(\.plan)), Apple's record \(sales)")
        // Whichever plan Apple names, somebody who has paid for one stands on the board, and one plan was sent to our server.
        XCTAssertEqual(said.last,"opening")
        XCTAssertEqual(MemberServer.orders.count,1)
    }
    func testMonthlyToYearlyKeepsTheBoardOpen() async throws {
        try await needsSimulatedErrors()        // the same stores do not answer a purchase of a running plan
        try await changes(from:.monthly,to:.yearly)
    }
    func testYearlyToMonthlyKeepsTheBoardOpen() async throws {
        try await needsSimulatedErrors()
        try await changes(from:.yearly,to:.monthly)
    }
    func testTwoQuickTapsBuyOnce() async throws {
        let before=session.revision
        try await tap(.monthly,times:2)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
        XCTAssertEqual(MemberServer.questions,1)
        // The second tap is answered as well, with what is going on: one word more, and never the end of the first.
        let said=await heard()
        XCTAssertEqual(said.count,4,"\(said)")
        XCTAssertTrue(Set(said)==["checking","confirm","opening"],"\(said)")
    }

    func testRestoreCancellationIsNotADeclinedPayment() async throws {
        let original=SubscriptionAccess.syncPurchases
        defer{SubscriptionAccess.syncPurchases=original}
        SubscriptionAccess.syncPurchases={throw StoreKitError.userCancelled}
        session.appleAction("restore")
        try await until("restore cancelled"){self.access.issue != nil && !self.access.busy}
        XCTAssertEqual(access.issue,.restoreClosed)
        XCTAssertTrue(access.needsRestore)
        XCTAssertTrue(access.products.isEmpty && !access.loadingPlans)
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(bought,0)
    }
    func testBillingRecoveryDoesNotDependOnPriceLookup() async throws {
        try await boughtBefore(.monthly)
        MemberServer.reply(.billing)
        let previous=SubscriptionAccess.sheetPlans
        defer{SubscriptionAccess.sheetPlans=previous}
        SubscriptionAccess.sheetPlans={XCTFail("do not load offers during billing recovery");return nil}
        session.appleAction("restore")
        try await until("billing help"){self.access.issue != nil && !self.access.busy}
        XCTAssertEqual(access.issue,.billing)
        XCTAssertTrue(access.products.isEmpty && !access.loadingPlans)
        XCTAssertEqual(bought,1)
    }
    func testSilentPriceLookupReleasesTheNativeSheet() async throws {
        let previous=SubscriptionAccess.sheetPlans
        defer{SubscriptionAccess.sheetPlans=previous}
        SubscriptionAccess.sheetPlans={
            try? await Task.sleep(for:.seconds(18))
            return nil
        }
        session.appleAction("subscribe")
        try await until("price lookup began"){self.access.loadingPlans}
        try await until("Restore is available",seconds:13){!self.access.loadingPlans && !self.access.busy}
        XCTAssertEqual(access.issue,.unavailable)
        XCTAssertEqual(bought,0)
    }

    // ---- Apple never answers which plan this account has (reported for real phones). Nothing may hang, and nothing may be made of the silence.

    func testRestoreEndsWithoutAnAnswerFromApple() async throws {
        appleIsSilent()
        session.appleAction("restore")
        try await until("an end of Restore"){self.access.issue != nil && !self.access.busy}
        XCTAssertEqual(access.issue,.restoring,"no answer is not the same as no plan")
        XCTAssertTrue(session.showPlans)
    }
    func testAppleSheetClosedWithoutAnAnswerLeavesTheButton() async throws {
        try await withCancelledPurchase("testAppleSheetClosedWithoutAnAnswerLeavesTheButton") { _ in
            appleIsSilent()
            try await tap(.monthly)
            try await over("cancelled")
        }
        SubscriptionAccess.entitlement=Self.noted(SubscriptionAccess.listed)
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
        XCTAssertEqual(MemberServer.orders.count,1)
    }
    func testAppleSilenceNeverSignsAMemberOut() async throws {
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        appleIsSilent()
        looked=false
        Task{
            await self.access.refresh(force:true)
            self.looked=true
        }
        try await until("the end of the look"){self.looked}
        let member=await session.memberCookie()
        XCTAssertEqual(member?.value.hasPrefix("apple.test-"),true)
    }
    func testClosingOurOwnSheetEndsTheLookForAPlan() async throws {
        appleIsSilent()
        session.appleAction("restore")
        try await until("our own sheet at work"){self.access.busy && self.session.presenter?.presentingViewController != nil}
        session.showPlans=false                 // what Close and a swipe do
        try await until("the app is free again",seconds:4){!self.access.busy}
        SubscriptionAccess.entitlement=Self.noted(SubscriptionAccess.listed)
        try await until("no sheet of ours"){self.session.presenter?.presentingViewController==nil}
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
    }

    // ---- after paying

    func testOpenMyBoardIsAnsweredWhileTheBoardIsOnItsWay() async throws {
        MemberServer.keepOrders()
        let before=session.revision
        try await tap(.monthly)
        try await until("Apple's yes on the page"){await self.heard().last=="opening"}
        try await until("our server at work"){MemberServer.orders.count==1}
        session.noteGesture()
        await post("restore")
        try await until("an answer to the tap"){await self.heard().count>3}
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm","opening","opening"])
        XCTAssertTrue(access.busy && access.purchased && !session.showPlans,"no screen of ours over the page")
        MemberServer.release()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
        XCTAssertEqual(MemberServer.orders.count,1)
    }
    func testAPlanOurServerCallsEndedIsNotCalledPaid() async throws {
        let simulates=try await storeSimulatesErrors()
        try await boughtBefore(.monthly)
        MemberServer.refuse()
        try await tap(.monthly)
        try await over(nil)
        let said=await heard()
        // On a slow phone the look for the plan can end without an answer; Apple then hands the old record back. The end is the same.
        XCTAssertTrue(said.first=="checking" && !said.contains("opening") && said.last?.contains("no running Prop Grader plan")==true,"\(said)")
        XCTAssertFalse(access.purchased)
        // Where the store has no simulated errors it does not answer a purchase of a running plan at all: the first half stands alone there.
        guard simulates else{return}
        // The next tap goes on to Apple, who never sells a running plan twice: closed, refused, or handed the same record back. Still not called paid.
        try await store.setSimulatedError(.generic(.userCancelled),forAPI:.purchase)
        try await tap(.monthly)
        try await over(nil)
        let next=await heard()
        XCTAssertEqual(Array(next.dropLast()),["checking","confirm"],"\(next)")
        XCTAssertTrue(next.last=="cancelled" || next.last?.contains("no running Prop Grader plan")==true
                      || next.last?.hasPrefix("failed: Apple hasn’t confirmed a payment")==true,"\(next)")
        XCTAssertFalse(access.purchased)
    }

    /// Both of the phone's own lists of plans never answer, so the app goes on to Apple, who hands the old record back as if it was sold now.
    func testAnOldPlanAppleHandsBackIsNotCalledSold() async throws {
        try await needsSimulatedErrors()        // the same stores do not answer a purchase of a running plan
        try await boughtBefore(.monthly)
        MemberServer.refuse()
        appleIsSilent()
        SubscriptionAccess.records={_ in []}
        SubscriptionAccess.statuses={_ in
            try? await Task.sleep(for:.seconds(3600))
            return nil
        }
        try await tap(.monthly)
        try await over(nil)
        let said=await heard()
        XCTAssertEqual(Array(said.prefix(2)),["checking","confirm"],"the lists were silent: \(said)")
        XCTAssertFalse(said.contains("opening") || said.contains{$0.contains("subscribed")},"\(said)")
        // The store of iOS 27 answers with a fault of its own here instead of the old record.
        if #available(iOS 27,*){}else{XCTAssertTrue(said.last?.contains("no running Prop Grader plan")==true,"\(said)")}
        XCTAssertFalse(access.purchased || session.showPlans)
        XCTAssertEqual(bought,1,"no second sale")
    }
    /// A plan our server turns down is not announced at a start of the app either, and no sheet of ours comes up by itself.
    func testAPlanTurnedDownAtTheStartOpensNothing() async throws {
        let waiting=try await askToBuy(.monthly)
        MemberServer.refuse()
        launchAgain()
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("our server's no"){self.access.issue == .ended && !self.access.busy}
        XCTAssertFalse(access.purchased || session.showPlans)
        launchAgain()
        try await Task.sleep(for:.seconds(4))
        XCTAssertFalse(access.purchased || session.showPlans,"nor at the next start")
        let member=await session.memberCookie()
        XCTAssertNil(member)
    }

    /// The approval comes at a start of the app while our server is down: nobody is called subscribed, no sheet comes up, and the plan is kept.
    func testAnApprovalWhileOurServerIsDownWaitsForItQuietly() async throws {
        SubscriptionAccess.pauses=[]            // only opening the app again counts here
        let waiting=try await askToBuy(.monthly)
        MemberServer.fail(true)
        launchAgain()
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the end of the question"){self.access.issue == .delivery && !self.access.busy}
        XCTAssertFalse(access.purchased || session.showPlans)
        // Opened again while our server is still down: as quiet as before.
        await session.returned()
        XCTAssertFalse(access.purchased || session.showPlans)
        MemberServer.fail(false)
        appleIsSilent()                         // the notice alone is enough
        let before=session.revision
        await session.returned()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    /// The same with the app left open: nobody has to do anything.
    func testAnApprovalOurServerMissedIsAskedAgainByItself() async throws {
        let waiting=try await askToBuy(.monthly)
        SubscriptionAccess.pauses=[1,2,3,5,5]
        MemberServer.fail(true)
        launchAgain()
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the end of the question"){self.access.issue == .delivery && !self.access.busy}
        let before=session.revision
        MemberServer.fail(false)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    /// Sold, not delivered, and the page that asked is gone: coming back to the app asks again without a sheet nobody asked for.
    func testComingBackToTheAppNeverBringsUpASheet() async throws {
        MemberServer.fail(true)
        try await tap(.monthly)
        try await over("failed: "+AccessIssue.delivery.words(paid:true))
        try await anotherPage()
        await session.returned()
        XCTAssertEqual(access.issue,.delivery)
        XCTAssertFalse(session.showPlans || access.busy)
        MemberServer.fail(false)
        let before=session.revision
        await session.returned()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    /// The page that asked is gone when the attempt fails, so our own sheet comes up. Closed during its own look, it ends that look: Apple's
    /// sheet does not come up afterwards, and ours does not come back.
    func testClosingOurSheetEndsTheLookAlsoAfterAPageThatIsGone() async throws {
        MemberServer.hold(failing:true)
        try await tap(.monthly)
        try await until("the question before a purchase"){MemberServer.questions==1}
        try await anotherPage()
        MemberServer.release()
        try await until("our own sheet"){self.session.showPlans && !self.access.busy && self.session.presenter?.presentingViewController != nil}
        try await until("its plans"){self.access.products.count==2 && !self.access.loadingPlans}
        MemberServer.reset();MemberServer.hold(failing:false)
        let attempt=Task{await self.access.buy()}
        try await until("the question of the sheet"){MemberServer.questions==1}
        session.showPlans=false
        try await until("the end of the look",seconds:8){!self.access.busy}
        MemberServer.release()
        await attempt.value
        XCTAssertFalse(session.showPlans || access.busy)
        XCTAssertEqual(bought,0)
    }
    /// Our server calls a plan ended that Apple sold here. Right after the sale that is Apple being late, later on it is so.
    func testASaleOurServerKeepsCallingEndedIsNotCalledPaidForEver() async throws {
        MemberServer.refuse()
        try await tap(.monthly)
        try await over("failed: "+AccessIssue.verification.words(paid:true))
        XCTAssertTrue(access.purchased)
        XCTAssertEqual(access.issue,.verification)
        XCTAssertEqual(MemberServer.denials,1)
        let sale=access.operation
        SubscriptionAccess.grace=0
        let original=SubscriptionAccess.syncPurchases
        defer{SubscriptionAccess.syncPurchases=original}
        // If another sync were started now, the cancellation would overwrite
        // the server's answer and could keep this member waiting two minutes.
        SubscriptionAccess.syncPurchases={
            XCTFail("A second denial of this sale must finish without another Apple sign-in")
            throw StoreKitError.userCancelled
        }
        session.appleAction("restore")
        XCTAssertTrue(session.showPlans)
        XCTAssertNotEqual(access.operation,sale)
        // SwiftUI presents the real sheet before its task starts Restore.
        // A quick completion may precede this test's first poll.
        try await until("Restore to start on the sheet"){
            self.access.busy || self.access.issue != nil
        }
        try await until("our server's second no",seconds:20){self.access.issue != nil && !self.access.busy}
        XCTAssertEqual(MemberServer.denials,2)
        XCTAssertEqual(access.issue,.ended)
        XCTAssertFalse(access.purchased)
        let member=await session.memberCookie()
        XCTAssertNil(member)
        try await until("the original purchase in the test store"){self.bought>0}
        XCTAssertEqual(bought,1)
        // A new explicit Restore is still allowed to ask Apple to sync.
        SubscriptionAccess.syncPurchases={throw StoreKitError.userCancelled}
        await access.restore()
        XCTAssertEqual(access.issue,.restoreClosed)
        XCTAssertTrue(access.needsRestore)
        XCTAssertEqual(bought,1)
    }
    func testOurServersClockIsRead() async throws {
        for ahead in [0.0,7200,-7200] {
            MemberServer.clock(ahead)
            let behind=try await AppleMemberAPI.checkReady()
            XCTAssertEqual(behind,ahead,accuracy:5)
        }
    }
    func testPendingNativeSaleOnlyChecksApprovalOnAnotherTap() async throws {
        store.askToBuyEnabled=true
        try await sheet(.yearly)
        await access.buy()
        XCTAssertEqual(access.issue,.pending)
        XCTAssertTrue(access.needsRestore)
        let first=try XCTUnwrap(store.allTransactions().last)
        let count=store.allTransactions().count
        let questions=MemberServer.questions
        await access.buy()
        XCTAssertEqual(store.allTransactions().count,count)
        XCTAssertEqual(MemberServer.questions,questions)
        XCTAssertEqual(access.issue,.pending)
        // A new presentation of the sheet does not switch plans or start a sale.
        access.prepare(destination:Site.purchasedBoard(nil),restore:false,plan:.monthly)
        await access.start()
        XCTAssertEqual(access.plan,.yearly)
        XCTAssertTrue(access.needsRestore)
        let sync=SubscriptionAccess.syncPurchases
        defer{SubscriptionAccess.syncPurchases=sync}
        SubscriptionAccess.syncPurchases={XCTFail("Checking approval must not start another Apple sign-in")}
        await access.checkApproval()
        XCTAssertEqual(access.issue,.pending)
        XCTAssertTrue(access.needsRestore)
        XCTAssertFalse(access.checkingApproval)
        XCTAssertEqual(access.plan,.yearly)
        XCTAssertEqual(store.allTransactions().count,count)
        XCTAssertEqual(MemberServer.questions,questions)
        let before=session.revision
        try store.approveAskToBuyTransaction(identifier:first.identifier)
        try await board(Self.yearly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testReviewAfterADeclineOnlyReloadsThePlans() async throws {
        try await sheet(.yearly)
        // The phone gets no new entitlement when a request is declined.
        UserDefaults.standard.set(true,forKey:"pg.apple.awaiting")
        access.issue = .pending
        await access.checkApproval(reviewPlans:true)
        XCTAssertNil(access.issue)
        XCTAssertEqual(access.plan,.yearly)
        XCTAssertEqual(access.products.count,2)
        XCTAssertFalse(access.busy || access.checkingApproval || access.loadingPlans)
        XCTAssertEqual(MemberServer.questions,0)
        XCTAssertEqual(bought,0)
        XCTAssertTrue(MemberServer.orders.isEmpty)
    }
    func testCheckingApprovalCannotReplaceAnExistingAppleMember() async throws {
        try await boughtBefore(.monthly)
        try await sheet(.monthly)
        let other=try await putDifferentAppleSession()
        UserDefaults.standard.set(true,forKey:"pg.apple.awaiting")
        access.issue = .pending
        MemberServer.reply(.otherMember)
        let before=session.revision
        await access.checkApproval(reviewPlans:true)
        let active=await session.memberCookie()
        XCTAssertEqual(active?.value,other)
        XCTAssertEqual(session.revision,before)
        XCTAssertEqual(MemberServer.replies,1)
        XCTAssertTrue(MemberServer.orders.isEmpty)
        XCTAssertEqual(access.issue,.conflict)
    }
    /// Our own sheet is swiped away while our server is asked about the approval.
    func testOurSheetClosedWhileAnApprovalIsCheckedStillOpensTheBoard() async throws {
        store.askToBuyEnabled=true
        try await sheet(.monthly)
        await access.buy()
        XCTAssertEqual(access.issue,.pending)
        MemberServer.keepOrders()
        let before=session.revision
        let waiting=try XCTUnwrap(store.allTransactions().last)
        try store.approveAskToBuyTransaction(identifier:waiting.identifier)
        try await until("our server at work"){MemberServer.orders.count==1}
        session.showPlans=false
        try await until("the end of what the sheet was about",seconds:10){!self.access.busy}          // SwiftUI tells it a moment after the sheet is gone
        XCTAssertEqual(MemberServer.orders.count,1)
        MemberServer.release()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    /// Restore on a phone whose list never answers: Apple's notice of the approval is enough.
    func testRestoreTakesAnApprovalThatComesMeanwhile() async throws {
        let waiting=try await askToBuy(.monthly)
        appleIsSilent()
        let before=session.revision
        session.appleAction("restore")
        try await until("our own sheet at work"){self.access.busy && self.session.presenter?.presentingViewController != nil}
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    /// Apple sold it, our server fails, and the phone's list is silent: "Open my board" still works, and the person stays called subscribed.
    func testOpenMyBoardAfterAFailedDeliveryNeedsNoList() async throws {
        MemberServer.fail(true)
        try await tap(.monthly)
        try await over("failed: "+AccessIssue.delivery.words(paid:true))
        XCTAssertTrue(access.purchased)
        appleIsSilent()
        MemberServer.fail(false)
        let before=session.revision
        session.appleAction("restore")
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }

    // ---- Apple is asked to sell, and its answer does not come

    /// `more`: so long the purchase may still answer by itself once Apple's list names the plan. `free`: after that nobody has to wait for it.
    private func holdSale(sells:Bool=true,more:Double=1,free:Double=600)->HeldSale {
        let held=HeldSale(sells:sells)
        heldSale=held
        SubscriptionAccess.wait=(look:1,more:more,free:free)
        held.install()
        return held
    }
    /// Apple's answer comes after all: no second exchange, no second board, no word and no sheet.
    private func changesNothing(_ held:HeldSale) async throws {
        let revision=session.revision,asked=MemberServer.ways,member=await session.memberCookie()
        held.release()
        try await until("Apple's late answer"){held.ended==1}
        try await Task.sleep(for:.seconds(3))
        let now=await session.memberCookie(),said=await heard()
        XCTAssertEqual(now?.value,member?.value)
        XCTAssertEqual(MemberServer.ways,asked)
        XCTAssertEqual(session.revision,revision)
        XCTAssertFalse(session.showPlans || access.busy)
        XCTAssertFalse(said.contains{$0=="cancelled" || $0.hasPrefix("failed")},"\(said)")
    }
    private static let unknown="failed: "+AccessIssue.unanswered.words(paid:false,sent:true)
    func testASaleAppleNeverAnswersForOpensTheBoard() async throws {
        noAppleSignIn()
        let held=holdSale(),before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        XCTAssertEqual([held.asked,held.ended],[1,0])
        XCTAssertEqual(MemberServer.ways,["asked"])
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm","opening"])
        try await until("the sale in the test store"){self.bought>0}
        XCTAssertEqual(bought,1)
    }
    func testALateAnswerAfterTheBoardChangesNothing() async throws {
        let held=holdSale(),before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        try await changesNothing(held)
    }
    /// Our server is just being asked when Apple's own answer comes: that question goes on, and it stays the only one.
    func testAnAnswerDuringTheDeliveryDoesNotEndIt() async throws {
        noAppleSignIn()
        let held=holdSale(),before=session.revision
        MemberServer.keepOrders()
        defer{MemberServer.release()}
        try await tap(.monthly)
        try await until("the question to our server"){!MemberServer.orders.isEmpty}
        held.release()
        try await until("Apple's late answer"){held.ended==1}
        try await Task.sleep(for:.seconds(1))
        MemberServer.release()
        try await board(Self.monthly,after:before)
        try await Task.sleep(for:.seconds(3))
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertEqual(session.revision,before+1)
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm","opening"])
    }
    func testALateErrorAfterTheBoardChangesNothing() async throws {
        let held=holdSale(),before=session.revision
        held.fault=StoreKitError.unknown
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        try await changesNothing(held)
    }
    /// The plan runs already, and Apple answers the purchase with an error.
    func testAnErrorAfterThePlanRunsStillOpensTheBoard() async throws {
        let held=holdSale(more:600),before=session.revision
        held.fault=StoreKitError.unknown
        try await tap(.monthly)
        try await until("the sale"){held.sold==1}
        try await Task.sleep(for:.seconds(2))
        held.release()
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertFalse(said.contains{$0=="cancelled" || $0.hasPrefix("failed")},"\(said)")
        XCTAssertEqual(MemberServer.ways,["asked"])
    }
    /// Nothing sold and no answer. After the minute Restore and Close work and Subscribe does not, on our sheet and on the page, until Apple answers.
    func testAMinuteWithoutAnAnswerFreesEverythingButBuying() async throws {
        let held=holdSale(sells:false,free:3)
        try await sheet(.monthly)
        let attempt=Task{await self.access.buy()}
        try await until("Apple's sheet"){held.asked==1}
        XCTAssertFalse(access.unlocked || access.needsRestore)
        try await until("the way out"){self.access.unlocked}
        XCTAssertTrue(access.busy && access.needsRestore && session.showPlans)
        await access.buy()
        // Only the sale is unanswered. Restore gets a completed, empty entitlement list.
        // testRestoreEndsWithoutAnAnswerFromApple covers a silent list.
        let entitlement=SubscriptionAccess.entitlement
        SubscriptionAccess.entitlement=Self.noted{_ in nil}
        SubscriptionAccess.syncPurchases={}
        await access.restore()
        SubscriptionAccess.entitlement=entitlement
        XCTAssertEqual(access.issue,.missing)
        XCTAssertTrue(access.needsRestore && access.unlocked)
        await access.buy()
        session.showPlans=false
        try await until("no sheet of ours"){self.session.presenter?.presentingViewController==nil}
        try await tap(.yearly)
        try await over(Self.unknown)
        XCTAssertEqual(held.asked,1,"nobody is sold a second plan beside a purchase without an answer")
        held.release()
        await attempt.value
        SubscriptionAccess.sale={try await $0()}
        let before=session.revision
        try await tap(.yearly)
        try await board(Self.yearly,after:before)
        try await until("the sale in the test store"){self.bought>0}
        XCTAssertEqual(bought,1)
    }
    /// Somebody who needs longer than a minute in Apple's sheet: the answer is taken as always.
    func testAnAnswerAfterTheMinuteOpensTheBoard() async throws {
        let held=holdSale(more:600,free:2),before=session.revision
        try await sheet(.monthly)
        let attempt=Task{await self.access.buy()}
        try await until("the sale and the way out"){held.sold==1 && self.access.unlocked}
        XCTAssertTrue(MemberServer.ways.isEmpty)
        held.release()
        await attempt.value
        try await board(Self.monthly,after:before)
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertEqual(session.revision,before+1)
    }
    func testAnAnswerAfterCloseOpensTheBoardOnce() async throws {
        let held=holdSale(more:600,free:2),before=session.revision
        SubscriptionAccess.entitlement=Self.noted{_ in nil}          // only Apple's answer, or its notice, is left
        SubscriptionAccess.records={_ in []}
        try await sheet(.monthly)
        let attempt=Task{await self.access.buy()}
        try await until("the sale and the way out"){held.sold==1 && self.access.unlocked}
        session.showPlans=false
        try await until("no sheet of ours"){self.session.presenter?.presentingViewController==nil && self.access.stage != .confirm}
        held.release()
        await attempt.value
        try await board(Self.monthly,after:before)
        try await Task.sleep(for:.seconds(3))
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertEqual(session.revision,before+1)
    }
    func testAnAnswerAfterASignOutOpensNothing() async throws {
        noAppleSignIn()
        let held=holdSale(more:600)
        try await tap(.monthly)
        try await until("the sale"){held.sold==1}
        await session.reset()
        held.release()
        try await until("Apple's late answer"){held.ended==1}
        try await Task.sleep(for:.seconds(3))
        try await staysOut()
        XCTAssertTrue(MemberServer.ways.isEmpty)
    }
    /// The plan ran before the tap, and the list names it only while Apple's sheet is up. It opens the board, and nobody reads of a payment.
    func testAPlanFromBeforeTheTapIsNotCalledPaid() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        try await Task.sleep(for:.seconds(5))          // a sale counts as new from three seconds before the tap on
        leavesPlanOut()
        SubscriptionAccess.records={_ in []}          // they would open the board before Apple's sheet
        SubscriptionAccess.statuses={_ in nil}
        SubscriptionAccess.pauses=[3,3,3,3]
        let held=holdSale(sells:false),before=session.revision
        MemberServer.fail(true)
        try await tap(.yearly)
        try await until("Apple's sheet"){held.asked==1}
        Self.leftOut=false
        try await until("our server's answer"){!MemberServer.ways.isEmpty && !self.access.busy}
        XCTAssertNil(access.issue)
        XCTAssertFalse(access.purchased || session.showPlans)
        MemberServer.fail(false)
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm"])
        XCTAssertEqual([held.asked,bought],[1,1])
    }
    /// The same with a list that stays blank: only Apple's other records name the plan, and only while its sheet is up.
    func testAPlanOnlyTheOtherRecordsNameOpensTheBoardBesideTheSheet() async throws {
        try await boughtBefore(.monthly)
        let known=try await proof()
        noAppleSignIn()
        try await Task.sleep(for:.seconds(5))          // a sale counts as new from three seconds before the tap on
        Self.leftOut=true
        listsAreEmpty{
            let out=await MainActor.run{PurchaseTests.leftOut}
            return out ? nil:known
        }
        let held=holdSale(sells:false),before=session.revision
        try await tap(.yearly)
        try await until("Apple's sheet"){held.asked==1}
        XCTAssertTrue(MemberServer.ways.isEmpty)
        Self.leftOut=false
        try await board(Self.monthly,after:before)
        let said=await heard()
        XCTAssertEqual(said,["checking","confirm"])
        XCTAssertEqual([held.asked,bought],[1,1])
    }
    /// Apple sold the plan, never answers the purchase, and its list stays blank.
    func testASaleWithoutAnAnswerOpensTheBoardWithABlankList() async throws {
        let held=holdSale(),before=session.revision
        listsAreEmpty()
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(MemberServer.ways,["asked"])
        try await changesNothing(held)
    }
    /// The sign-in ends an attempt. As long as Apple owes its answer to it, there is no second one.
    func testTheSignInIsNoWayToASecondSale() async throws {
        let held=holdSale(sells:false)
        try await tap(.monthly)
        try await until("Apple's sheet"){held.asked==1}
        try await signInFromThePage()
        session.cancelLogin()
        try await tap(.yearly)
        try await over(Self.unknown)
        XCTAssertEqual(held.asked,1)
        held.release()
        try await until("Apple's late answer"){held.ended==1 && !self.access.busy}
        SubscriptionAccess.sale={try await $0()}
        let before=session.revision
        try await tap(.yearly)
        try await board(Self.yearly,after:before)
        try await until("the sale in the test store"){self.bought>0}
        XCTAssertEqual(bought,1)
    }
    func testRestoreAfterAMinuteOpensTheSoldPlan() async throws {
        noAppleSignIn()
        let held=holdSale(more:600,free:2),before=session.revision
        try await tap(.monthly)
        try await until("the sale and the way out"){held.sold==1 && self.access.unlocked}
        session.appleAction("restore")
        try await board(Self.monthly,after:before)
        XCTAssertEqual(MemberServer.ways,["asked"])
        try await changesNothing(held)
    }
    /// The page's button after the minute looks for the plan first, and finds it.
    func testSubscribeAfterAMinuteOpensTheSoldPlan() async throws {
        let held=holdSale(more:600,free:2),before=session.revision
        try await tap(.monthly)
        try await until("the sale and the way out"){held.sold==1 && self.access.unlocked}
        await post(.yearly,gesture:true)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(MemberServer.ways,["asked"])
        try await until("the sale in the test store"){self.bought>0}
        XCTAssertEqual([held.asked,bought],[1,1])
    }

    // ---- Apple knows this person as a subscriber, and the phone has no session of ours

    /// What happened to the owner on December 27: subscribed, the website's Sign out, the sales screens at the next launch, a tap on Restore.
    func testSignOutOnTheWebsiteEndsWithThisRunOfTheApp() async throws {
        noAppleSignIn()
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        try await until("the first purchase is over"){!self.access.busy}
        try await signOut()
        try await staysOut()
        try await launch()
        try await opensByItself(after:0)
        XCTAssertEqual(bought,1)
    }
    /// The same with "Sign out and clear website data" of the app's own menu.
    func testSignOutInTheAppEndsWithThisRunOfTheApp() async throws {
        noAppleSignIn()
        let before=session.revision
        try await tap(.yearly)
        try await board(Self.yearly,after:before)
        try await until("the first purchase is over"){!self.access.busy}
        let listener=ObjectIdentifier(access)
        await session.reset()
        try await staysOut()
        XCTAssertEqual(ObjectIdentifier(access),listener,"Clearing data and returning must reuse the listener")
        try await launch()
        try await opensByItself(Self.yearly,after:0)
        XCTAssertEqual(bought,1)
    }
    func testAfterASignOutARestoreBringsTheOpeningByItselfBack() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        await session.reset()
        try await staysOut()
        let before=session.revision
        await access.restore()
        try await board(Self.monthly,after:before)
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertFalse(session.signedOut)
        await loseSession()
        let lost=session.revision
        await session.returned()
        try await opensByItself(after:lost)
    }
    func testManualSignInOnASharedPhoneStillAllowsRestore() async throws {
        let defaults=UserDefaults.standard
        let previous=defaults.object(forKey:PhoneSignIn.manualKey)
        defaults.set(true,forKey:PhoneSignIn.manualKey)
        defer{defaults.set(previous,forKey:PhoneSignIn.manualKey)}
        try await boughtBefore(.monthly)
        try await listed()                   // a list that is late is another case's: here Restore may not need Apple's sign-in
        noAppleSignIn()
        try await launch()
        await starting?.value
        await session.returned()
        try await nothingOpened()
        XCTAssertTrue(MemberServer.ways.isEmpty)
        await access.restore()
        try await board(Self.monthly,after:0)
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertFalse(PhoneSignIn.automatic)
        XCTAssertEqual(bought,1)
    }
    func testALaunchWithoutASessionOpensTheBoard() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        try await launch()
        try await opensByItself(after:0)
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertEqual(places,[Site.board().absoluteString])
        XCTAssertEqual(bought,1)
    }
    func testComingBackWithoutASessionOpensTheBoard() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let before=session.revision
        await session.returned()
        try await opensByItself(after:before)
        XCTAssertEqual(MemberServer.ways,["open"])
    }
    /// Most launches without a session are new buyers: the page is on its way before Apple is asked, and nothing else happens.
    func testANewBuyerGetsThePageFirstAndNothingElse() async throws {
        noAppleSignIn()
        Self.pageAtLook=[]
        try await launch(){
            PurchaseTests.launched=session
            SubscriptionAccess.entitlement=Self.noted{passed in
                await MainActor.run{PurchaseTests.pageAtLook.append(PurchaseTests.launched?.web.url)}
                return await SubscriptionAccess.listed(passed)
            }
        }
        await starting?.value
        XCTAssertEqual(Self.pageAtLook.map{$0?.host},[Site.publicRoot.host])
        try await nothingOpened()
        appleIsSilent()
        await session.returned()
        try await nothingOpened()
        XCTAssertTrue(MemberServer.ways.isEmpty)
    }
    func testASignInWithWhopIsLeftAlone() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        // Under way: nothing begins under it.
        SubscriptionAccess.entitlement=Self.noted{_ in nil}
        try await openSignIn()
        SubscriptionAccess.entitlement=Self.noted(SubscriptionAccess.listed)
        await session.returned()
        XCTAssertTrue(session.signingIn && MemberServer.ways.isEmpty)
        // Finished: that member stays, in this run and at the next launch.
        let answer=["Set-Cookie":"cs2s=user_test.member; Path=/; Max-Age=3600; Secure; HttpOnly"]
        let member=try XCTUnwrap(HTTPCookie.cookies(withResponseHeaderFields:answer,for:Site.memberRoot).first)
        await session.web.configuration.websiteDataStore.httpCookieStore.setCookie(member)
        session.cancelLogin()
        let before=session.revision
        await session.returned()
        XCTAssertEqual(session.revision,before)
        try await launch()
        await starting?.value
        await session.returned()
        let now=await session.memberCookie()
        XCTAssertEqual(now?.value,member.value)
        XCTAssertTrue(MemberServer.ways.isEmpty && session.revision==0 && !session.showPlans && !session.signingIn)
    }
    func testOurServersNoAtALaunchIsQuietAndNotAskedForAgain() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        for (reply,issue) in [(MemberServer.Reply.ended,AccessIssue.ended),(.billing,.billing)] {
            MemberServer.reset();MemberServer.reply(reply)
            try await launch()
            try await until("our server's no"){self.access.issue==issue && !self.access.busy}
            await starting?.value
            await session.returned()
            XCTAssertEqual(MemberServer.ways,["open"])
            try await nothingOpened()
        }
    }
    func testADeletedAccountComesBackOnlyByATap() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        MemberServer.reply(.deleted)
        try await launch()
        try await until("our server's no"){MemberServer.ways.count==1 && self.access.issue != nil && !self.access.busy}
        await starting?.value
        await session.returned()
        XCTAssertEqual(MemberServer.ways,["open"])
        try await nothingOpened()
        await access.restore()               // no detour over Apple's sign-in either
        try await board(Self.monthly,after:0)
        XCTAssertEqual(MemberServer.ways,["open","asked"])
    }
    func testOurServerDownAtALaunchIsAskedAgainByItself() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        SubscriptionAccess.pauses=[5,3,5,5,10,20]
        MemberServer.fail(true)
        try await launch()
        try await until("the first try"){self.access.issue == .delivery && !self.access.busy}
        try await nothingOpened()
        MemberServer.fail(false)
        try await opensByItself(after:0)
    }
    func testOurServerDownAtALaunchIsAskedAgainOnReturn() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        SubscriptionAccess.pauses=[]
        MemberServer.fail(true)
        try await launch()
        try await until("the first try"){self.access.issue == .delivery && !self.access.busy}
        await starting?.value
        await session.returned()
        try await nothingOpened()
        MemberServer.fail(false)
        await session.returned()
        try await opensByItself(after:0)
    }
    // ---- opened, and Apple's list gives no answer

    func testASilentListAtALaunchIsAskedAgainByItself() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=slowList(silent:1,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[5,3,5,5,10,20]
        try await launch()
        await starting?.value
        XCTAssertEqual(list.questions,1)
        try await nothingOpened()
        try await opensByItself(after:0)
        XCTAssertGreaterThan(list.questions,1)
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertEqual(places,[Site.board().absoluteString])
        XCTAssertEqual(bought,1)
    }
    /// More questions than there are pauses: the last pause goes on.
    func testAListThatStaysSilentIsAskedWhileThePageIsOpen() async throws {
        noAppleSignIn()
        let list=slowList(silent:Int.max,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[1,1]
        try await launch()
        try await until("a question after the last pause"){list.questions>3}
        try await nothingOpened()
        XCTAssertTrue(MemberServer.ways.isEmpty && session.canUseApple)
    }
    /// The page is the same one as before, nothing covers it, it is told nothing, and its Subscribe button sells as always.
    func testTheSignedOutPageStaysUsableWhileTheListIsSilent() async throws {
        noAppleSignIn()
        let list=slowList(silent:Int.max,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[1,1,1,1,1]
        let before=session.revision
        await session.returned()
        try await until("the second question"){list.questions>1}
        let same=await js("return String(Array.isArray(window.said) && window.said.length===0)")
        XCTAssertEqual(same,"true")
        XCTAssertFalse(session.loading || access.busy || session.showPlans || session.signingIn)
        XCTAssertEqual(session.revision,before)
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertEqual(bought,1)
    }
    /// The tap on Restore ends the tries, and the first question's own answer comes too late to count.
    func testRestoreDuringASilentListIsTheOnlyExchange() async throws {
        try await boughtBefore(.monthly)
        let list=slowList(silent:1,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[8,1,1,1]
        let before=session.revision
        await session.returned()
        XCTAssertEqual(list.questions,1)
        session.appleAction("restore")
        list.release()
        try await board(Self.monthly,after:before)
        try await Task.sleep(for:.seconds(12))
        XCTAssertEqual(MemberServer.ways,["asked"])
        XCTAssertEqual(session.revision,before+1)
        XCTAssertFalse(session.showPlans)
        XCTAssertEqual(bought,1)
    }
    /// "No plan" is no last word, also if it is the first question's answer and comes after the limit. The person sees nothing of it.
    func testNoPlanIsAskedAboutAgainWhileThePageIsOpen() async throws {
        noAppleSignIn()
        SubscriptionAccess.pauses=[1,1]
        for late in [false,true] {
            let list=slowList(silent:1){_ in nil}
            try await launch()
            await starting?.value
            if late {list.release()}
            try await until("a question after the last pause"){list.questions>4}
            try await nothingOpened()
            XCTAssertTrue(MemberServer.ways.isEmpty && session.canUseApple)
        }
    }
    /// What a paying member met on iOS 26.2: the list answers, and the plan that runs is not in it yet. Nobody taps.
    func testAPlanLeftOutOfTheListAtFirstStillOpensTheBoard() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=SlowList(silent:0,SubscriptionAccess.listed)
        SubscriptionAccess.entitlement=Self.noted{passed in
            let plan=await list.ask(passed)
            return list.questions<=3 ? nil:plan
        }
        SubscriptionAccess.pauses=[1]
        try await launch()
        try await opensByItself(after:0)
        XCTAssertGreaterThan(list.questions,3)
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertEqual(bought,1)
    }
    /// Apple names the plan while iPhone options is open. It stays closed as long as they are, and opens after them.
    func testAPlanNamedUnderTheOptionsOpensWhenTheyAreClosed() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=HeldList()
        SubscriptionAccess.entitlement=Self.noted{passed in
            await list.wait()
            return await SubscriptionAccess.listed(passed)
        }
        SubscriptionAccess.pauses=[1]
        let before=session.revision,app=session!
        let look=Task{await app.returned()}
        try await until("the look for a plan"){list.wasAsked}
        app.options=true
        try await until("the options on the screen"){app.presenter?.presentingViewController != nil}
        list.release()
        await look.value
        try await Task.sleep(for:.seconds(4))
        XCTAssertTrue(app.options && app.revision==before && MemberServer.ways.isEmpty)
        app.options=false
        try await opensByItself(after:before)
        XCTAssertEqual(MemberServer.ways,["open"])
    }
    /// Nothing the app finds by itself takes the place of our page for paying on the web. Left again, the board opens.
    func testThePayPageIsLeftAlone() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        SubscriptionAccess.pauses=[1]
        _=page.loadSimulatedRequest(URLRequest(url:Site.publicRoot.appendingPathComponent("pay")),responseHTML:"<!doctype html><title>Pay page</title>")
        try await until("the pay page"){await self.js("return document.title")=="Pay page" && !self.page.isLoading}
        let before=session.revision
        await session.returned()
        try await Task.sleep(for:.seconds(4))
        XCTAssertTrue(session.paying && session.revision==before && MemberServer.ways.isEmpty)
        _=page.loadSimulatedRequest(URLRequest(url:Site.publicRoot),responseHTML:"<!doctype html><title>Another page</title>")
        try await opensByItself(after:before)
        XCTAssertEqual(MemberServer.ways,["open"])
    }
    func testASignOutEndsTheLooksForAPlanLeftOut() async throws {
        noAppleSignIn()
        try await boughtBefore(.monthly)
        let list=slowList(silent:0){_ in nil}
        SubscriptionAccess.pauses=[1]
        await session.returned()
        try await until("the looks"){list.questions>2}
        await session.reset()
        let asked=list.questions,revision=session.revision
        try await Task.sleep(for:.seconds(5))
        try await staysOut()
        XCTAssertEqual(list.questions,asked)
        XCTAssertEqual(session.revision,revision)
        XCTAssertTrue(MemberServer.ways.isEmpty)
    }
    func testASignOutEndsTheTries() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=slowList(silent:1,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[5,1,1,1]
        await session.returned()
        XCTAssertEqual(list.questions,1)
        await session.reset()
        let revision=session.revision
        list.release()
        try await Task.sleep(for:.seconds(10))
        try await staysOut()
        XCTAssertEqual(list.questions,1)
        XCTAssertEqual(session.revision,revision)
        XCTAssertTrue(MemberServer.ways.isEmpty)
    }
    func testALateAnswerToTheFirstQuestionOpensTheBoard() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=slowList(silent:1,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[600]
        try await launch()
        await starting?.value
        try await nothingOpened()
        list.release()
        try await opensByItself(after:0)
        XCTAssertEqual(list.questions,1)
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertEqual(bought,1)
    }
    /// The second question has found the plan, and the first one is answered while our server is asked: one exchange.
    func testALateAnswerDuringTheOpeningIsNotSentAsWell() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=slowList(silent:1,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[1,1,1,1]
        MemberServer.keepOrders()
        try await launch()
        try await until("our server at work"){MemberServer.orders.count==1}
        list.release()
        try await Task.sleep(for:.seconds(4))
        XCTAssertEqual(MemberServer.ways,["open"])
        MemberServer.release()
        try await opensByItself(after:0)
        try await Task.sleep(for:.seconds(4))
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertEqual(session.revision,1)
    }
    /// The list answers at the very end of the six seconds, a little before or after it. The next try is too far away to help.
    func testAnAnswerRightAtTheLimitOpensTheBoardOnce() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        SubscriptionAccess.pauses=[600]
        var known:SubscriptionAccess.Proof?
        try await until("the plan in the phone's own list"){
            let list=SubscriptionAccess.listed
            known=await within(6){await list(nil)}
            return known != nil
        }
        let plan=known
        for wait in [5990,6000,6005,6020] {
            SubscriptionAccess.entitlement=Self.noted{_ in
                try? await Task.sleep(for:.milliseconds(wait))
                return plan
            }
            let before=session.revision
            await session.returned()
            try await opensByItself(after:before)
            try await Task.sleep(for:.seconds(1))
            XCTAssertEqual(MemberServer.ways,["open"],"answered after \(wait) ms")
            XCTAssertEqual(session.revision,before+1)
            MemberServer.reset()
            await loseSession()
        }
        XCTAssertEqual(bought,1)
    }

    // ---- the tries belong to one opening of the app

    /// Our server is down at an opening, somebody taps, and nothing comes of the tap: the tries of before do not go on behind it. The next
    /// opening of the app begins anew.
    private func triesEnd(after tap:@MainActor () async throws -> Void) async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        SubscriptionAccess.pauses=[8,2,2,2]
        MemberServer.fail(true)
        await session.returned()
        try await until("the first try"){self.access.issue == .delivery && !self.access.busy}
        let opening=access.operation
        try await tap()
        XCTAssertNotEqual(access.operation,opening)
        XCTAssertFalse(access.busy || session.showPlans || session.signingIn)
        let before=session.revision,asked=MemberServer.ways.count
        MemberServer.fail(false)
        try await Task.sleep(for:.seconds(18))
        let member=await session.memberCookie()
        XCTAssertNil(member)
        XCTAssertEqual(MemberServer.ways.count,asked)
        XCTAssertEqual(session.revision,before)
        await session.returned()
        try await opensByItself(after:before)
        XCTAssertEqual(MemberServer.ways.count,asked+1)
        XCTAssertEqual(bought,1)
    }
    func testAClosedSignInEndsTheTriesOfBefore() async throws {
        try await triesEnd{
            try await self.signInFromThePage()
            self.session.cancelLogin()
        }
    }
    func testAClosedPlanSheetEndsTheTriesOfBefore() async throws {
        try await triesEnd{
            try await self.sheet(.monthly)
            self.session.showPlans=false
            try await self.until("no sheet of ours"){self.session.presenter?.presentingViewController==nil}
        }
    }
    /// Apple's list had no plan before the tap, and names it while our sheet or the sign-in is open: nothing moves under them. Nothing comes of
    /// the tap, the looks go on, and the board opens.
    private func looksGoOn(open:@MainActor () async throws -> Void,close:@MainActor () async throws -> Void) async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        leavesPlanOut()
        SubscriptionAccess.pauses=[1]
        await session.returned()
        try await open()
        Self.leftOut=false
        let before=session.revision
        try await Task.sleep(for:.seconds(4))
        XCTAssertTrue(session.showPlans || session.signingIn)
        XCTAssertTrue(session.revision==before && MemberServer.ways.isEmpty)
        try await close()
        try await opensByItself(after:before)
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertEqual(bought,1)
    }
    func testTheLooksGoOnAfterAClosedSignIn() async throws {
        try await looksGoOn(open:{try await self.signInFromThePage()},close:{self.session.cancelLogin()})
    }
    func testTheLooksGoOnAfterAClosedPlanSheet() async throws {
        try await looksGoOn(open:{try await self.sheet(.monthly)},close:{self.session.showPlans=false})
    }
    /// Our server says how long it wants to be left alone. The app's own questions keep to that, also when it is opened again. A tap does not
    /// have to. Without such a word the time between two questions grows.
    func testABusyServerIsLeftAlone() async throws {
        XCTAssertEqual((1...10).map{SubscriptionAccess.rest(after:$0)},[0,0,0,0,0,60,120,240,300,300])
        try await boughtBefore(.monthly)
        noAppleSignIn()
        SubscriptionAccess.pauses=[1]
        MemberServer.reply(.later)
        try await launch()
        try await until("the first question"){self.access.issue == .delivery && !self.access.busy}
        await starting?.value
        try await Task.sleep(for:.seconds(4))
        await session.returned()
        try await nothingOpened()
        XCTAssertEqual(MemberServer.ways,["open"])
        MemberServer.reply(.ok)
        await access.restore()
        try await board(Self.monthly,after:0)
        XCTAssertEqual(MemberServer.ways,["open","asked"])
    }
    /// Somebody who waits for an approval and only looks at the sign-in meanwhile still gets the board by itself.
    func testAnAwaitedApprovalKeepsItsTriesAfterAClosedSignIn() async throws {
        let waiting=try await askToBuy(.monthly)
        SubscriptionAccess.pauses=[8,3,3,3,5,5,10,20]
        MemberServer.fail(true)
        launchAgain()
        try store.approveAskToBuyTransaction(identifier:waiting)
        try await until("the end of the question"){self.access.issue == .delivery && !self.access.busy}
        let opening=access.operation
        try await signInFromThePage()
        session.cancelLogin()
        XCTAssertNotEqual(access.operation,opening)
        // The closing sign-in asks once by itself. After that only the tries are left.
        try await until("the question after the sign-in"){MemberServer.ways.count>1 && !self.access.busy}
        let before=session.revision
        MemberServer.fail(false)
        try await board(Self.monthly,after:before)
        XCTAssertEqual(bought,1)
    }
    func testADeletedAccountStaysClosedAfterASilentList() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=slowList(silent:1,SubscriptionAccess.listed)
        SubscriptionAccess.pauses=[1,1,1,1]
        MemberServer.reply(.deleted)
        try await launch()
        try await until("our server's no"){MemberServer.ways.count==1 && self.access.issue != nil && !self.access.busy}
        list.release()
        try await Task.sleep(for:.seconds(4))
        await session.returned()
        XCTAssertEqual(MemberServer.ways,["open"])
        try await nothingOpened()
    }
    func testAShortcutOpensItsPlaceInsteadOfTheWhopSignIn() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        // In the running app, and as the start of it.
        watch()
        let before=session.revision
        await session.quickAction("slips")
        try await opensByItself(after:before)
        XCTAssertEqual(places,[Site.board("slips").absoluteString])
        try await until("the first opening is over"){!self.access.busy}
        await loseSession()
        MemberServer.reset()
        try await launch("picks")
        try await opensByItself(after:0)
        await starting?.value
        XCTAssertEqual(places,[Site.board("picks").absoluteString])
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertFalse(session.signingIn)
    }
    func testASharedLineOpensForASubscriberWithoutASession() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let line=try XCTUnwrap(Site.shareURL(["nba","player","points","full_game","prizepicks","11.5"]))
        try await launch(link:line)
        try await opensByItself(after:0)
        await starting?.value
        XCTAssertEqual(places,[line.absoluteString])
        XCTAssertEqual(MemberServer.ways,["open"])
        XCTAssertFalse(session.signingIn)
    }
    func testOurOwnSheetWinsOverTheLookOfAReturn() async throws {
        try await boughtBefore(.monthly)
        noAppleSignIn()
        let list=HeldList()
        SubscriptionAccess.entitlement=Self.noted{passed in
            await list.wait()
            return await SubscriptionAccess.listed(passed)
        }
        let before=session.revision,app=session!
        let look=Task{await app.returned()}
        try await until("the look for a plan"){list.wasAsked}
        app.openPlans()
        list.release()
        await look.value
        XCTAssertTrue(app.showPlans && app.revision==before && MemberServer.ways.isEmpty)
    }
    /// A plan is on its way to its board: the sales page behind the opening cover is not shown, unless nothing comes of the plan.
    func testTheOpeningCoverHidesTheSalesPageWhileAPlanIsOpened() async throws {
        let usual=GraderSession.cover
        defer{GraderSession.cover=usual}
        GraderSession.cover=120
        let app=GraderSession()
        XCTAssertTrue(app.loading)
        app.hold(true)
        _=app.web.loadSimulatedRequest(URLRequest(url:Site.publicRoot),responseHTML:"<!doctype html><title>Sales page</title>")
        try await until("the page behind the cover"){app.web.title=="Sales page" && !app.web.isLoading}
        try await Task.sleep(for:.seconds(3))
        XCTAssertTrue(app.loading)
        app.hold(false)
        XCTAssertFalse(app.loading)
        app.hold(true)
        XCTAssertFalse(app.loading,"a page somebody reads is never covered again")
    }

    // ---- the app never ends a session on its own guess

    func testAnEmptyListKeepsTheSession() async throws {
        let (member,revision)=try await subscribed()
        SubscriptionAccess.entitlement=Self.noted{_ in nil}
        await access.refresh(force:true)
        let now=await session.memberCookie()
        XCTAssertEqual(now?.value,member)
        XCTAssertEqual(session.revision,revision)
        XCTAssertTrue(MemberServer.ways.isEmpty)
    }
    func testAPaymentAppleStillTriesKeepsTheSession() async throws {
        let (member,revision)=try await subscribed()
        MemberServer.reply(.billing)
        await access.refresh(force:true)
        let now=await session.memberCookie()
        XCTAssertEqual(now?.value,member)
        XCTAssertEqual(session.revision,revision)
        XCTAssertEqual(MemberServer.ways,["renew"])
        XCTAssertFalse(session.showPlans)
    }
    /// Our server has the screen for a plan that ended. The app asks for it once, not under our own sheet, and the session stays.
    func testAnEndedPlanShowsOurServersScreenAndKeepsTheSession() async throws {
        let (member,revision)=try await subscribed()
        MemberServer.reply(.ended)
        session.openPlans()
        await access.refresh(force:true)
        XCTAssertEqual(session.revision,revision)
        session.showPlans=false
        watch()
        await access.refresh(force:true)
        XCTAssertEqual(session.revision,revision+1)
        await access.refresh(force:true)
        XCTAssertEqual(session.revision,revision+1,"once")
        let now=await session.memberCookie()
        XCTAssertEqual(now?.value,member)
        XCTAssertEqual(MemberServer.ways,["renew","renew","renew"])
        XCTAssertEqual(places,[Site.board().absoluteString])
    }

    // ---- the running app, back at the start for every case

    override func setUp() async throws {
        continueAfterFailure=false
        // A wait has to end before the case does, or nobody reads what it waited for. On iOS 18.6 the start of a case took 90 s, and one wait has 150.
        over=false
        executionTimeAllowance=Self.answered ? (Self.patience>100 ? 480:240):600
        // Kept by the phone, so a case that crashed under it left it on: then no plan opened the board by itself in all cases after it (iOS 18.6, Dec 27).
        UserDefaults.standard.removeObject(forKey:PhoneSignIn.manualKey)
        MemberServer.install()
        MemberServer.beginCase()
        ListLog.shared.clear()
        SubscriptionAccess.entitlement=Self.noted(SubscriptionAccess.listed)
        let file=try XCTUnwrap(Bundle(for:PurchaseTests.self).url(forResource:"Plans",withExtension:"storekit"))
        store=try SKTestSession(contentsOf:file)
        store.resetToDefaultState()
        store.clearTransactions()
        store.disableDialogs=true
        try await until("the app's own session",seconds:90){
            self.session=Self.running()
            return self.session != nil && (self.session.web.url != nil || self.session.issue != nil)
        }
        if Self.offTheBoard==nil {
            // After a purchase the app opens the member board. The cookie here is made up: that request stays on this machine.
            let rules=#"[{"trigger":{"url-filter":"^https://cs2-scout\\.onrender\\.com/"},"action":{"type":"block"}}]"#
            let rule=try await WKContentRuleListStore.default().compileContentRuleList(forIdentifier:"TestsStayOffTheBoard",encodedContentRuleList:rules)
            session.web.configuration.userContentController.add(try XCTUnwrap(rule))
            Self.offTheBoard=rule
        }
        session.showPlans=false
        session.signedOut=true
        access.cancel()
        // A previously responsive test store can stall again between cases, particularly on iOS 18.
        // Never attach an observer until the current session has answered cleanly twice.
        let budget:Double=Self.answered ? Swift.max(60,Self.patience):300
        let readSeconds=Self.patience>100 ? 18:6
        var cleanReads=0,handed=Date()
        let reload:@MainActor () -> Void = {
            handed=Date()
            guard let again=try? SKTestSession(contentsOf:file) else{return}
            again.resetToDefaultState();again.clearTransactions();again.disableDialogs=true
            self.store=again
            cleanReads=0
            print("PURCHASE SETUP reloaded local test store",self.name)
        }
        let clean:@MainActor () async -> Bool = {
            // Give the second observation a chance before replacing the session.
            if cleanReads==0,Date().timeIntervalSince(handed)>30 {reload()}
            let list=SubscriptionAccess.listed
            let left:Bool?=await within(readSeconds){await list(nil) != nil}
            guard !self.over else{return false}
            // Silence is not evidence of an empty list. A prior approval must
            // not satisfy the pending step in another case.
            guard let left else{
                cleanReads=0
                print("PURCHASE SETUP entitlement read timed out",self.name)
                return false
            }
            let drained=await Self.drainTestOrders(readSeconds:readSeconds)
            guard !self.over else{return false}
            let local = !self.store.allTransactions().isEmpty
            if left || !drained || local {
                cleanReads=0
                print("PURCHASE SETUP retry",self.name,"entitled",left,"queue confirmed empty",drained,"local records",local)
                self.store.clearTransactions()
                return false
            }
            cleanReads+=1
            return cleanReads==2
        }
        try await until("no plan left over from the case before",seconds:budget,clean)
        // A price lookup can require a replacement test store as well. The
        // two empty reads of the previous store cannot certify that one.
        var since=Date()
        try await until("the two test plans at their prices",seconds:120){
            if cleanReads==2,Date().timeIntervalSince(since)>15 {
                since=Date()
                reload()
            }
            if cleanReads<2 {
                guard await clean() else{return false}
                since=Date()
            }
            // until() cannot poll the clock while its callback is suspended.
            // Bound each store read so the existing reinitialization can run.
            let ids=[Self.monthly,Self.yearly]
            let plans:[Product]=await within(18){try? await Product.products(for:ids)} ?? []
            return plans.count==2 && plans.allSatisfy{$0.displayName=="Test plan"}
        }
        try going()
        Self.answered=true
        session.signedOut=false
        launchAgain()
        let quote:[String:String]?=await within(18){try? await SubscriptionAccess.prices()}
        let prices=try XCTUnwrap(quote,"The local store did not return the plan prices")
        XCTAssertEqual(prices,["monthly":"$19.99","yearly":"$199.99"])
        try await signedOutPage()
        MemberServer.reset()
    }
    override func tearDown() async throws {
        over=true
        // A page that has left the screen can stop answering: then the line below, with the plan our server was asked for, never came.
        let said:[String]=await within(5){await self.heard()} ?? ["no answer"]
        print("PURCHASE iOS \(UIDevice.current.systemVersion) \(name) page \(said) orders \(MemberServer.orders.map{$0.plan+" "+$0.store}) issue \(String(describing:session?.subscriptions.issue)) sold \((store?.allTransactions() ?? []).map{"\($0.identifier) \($0.purchaseDate.timeIntervalSince1970)"}) now \(Date().timeIntervalSince1970)")
        SubscriptionAccess.entitlement=SubscriptionAccess.listed
        SubscriptionAccess.statuses=SubscriptionAccess.asked
        SubscriptionAccess.records=SubscriptionAccess.kept
        SubscriptionAccess.grace=600;SubscriptionAccess.pauses=[10,10,20,20,30]
        SubscriptionAccess.syncPurchases={try await AppStore.sync()}
        watching=nil
        starting?.cancel()
        session?.showPlans=false
        session?.options=false
        session?.cancelLogin()
        session?.subscriptions.cancel()
        if let heldSale {                    // a purchase without an answer keeps its listener alive, and that must not meet the next case
            heldSale.release()
            for _ in 0..<100 where heldSale.ended<heldSale.asked {try? await Task.sleep(for:.milliseconds(50))}
        }
        heldSale=nil
        SubscriptionAccess.sale={try await $0()}
        SubscriptionAccess.wait=(look:10,more:5,free:60)
        await endSimulatedLaunch()
        if let host=session {
            // Retire the ordinary test listener too. The app and its window stay alive.
            host.signedOut=true
            host.subscriptions=SubscriptionAccess(owner:host)
        }
        // XCTest retains completed cases. Release the harness's references
        // even for tests that only borrowed the host app's window.
        page=nil
        session=nil
        MemberServer.reset()
        if store != nil{_=await Self.drainTestOrders()}
        store?.resetToDefaultState()
        store?.clearTransactions()
    }
    // within() can return while Apple's enumeration is still running. It must never
    // finish a future test's sale. Collect a finite batch first, with no side effects.
    // Returning true requires an observed empty list. Setup checks again after a drain.
    private static func drainTestOrders(readSeconds:Int=6) async -> Bool {
        let batch:[StoreKit.Transaction]?=await within(readSeconds){
            var records=[StoreKit.Transaction]()
            for await item in StoreKit.Transaction.unfinished {
                guard case .verified(let record)=item else{return nil}
                records.append(record)
            }
            return records
        }
        guard let batch else{return false}
        for record in batch {
            guard record.environment == .xcode,record.productID==monthly || record.productID==yearly else{return false}
            let done:Bool?=await within(6){await record.finish();return true}
            if done != true{return false}
        }
        return batch.isEmpty
    }
    /// The session of the app that hosts this test, found by its browser on the screen.
    private static func running()->GraderSession? {
        func browser(_ view:UIView)->WKWebView? {
            if let web=view as? WKWebView{return web}
            for next in view.subviews {if let web=browser(next){return web}}
            return nil
        }
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            for window in scene.windows {
                if let session=browser(window)?.navigationDelegate as? GraderSession{return session}
            }
        }
        return nil
    }
    /// What a new launch of the app does about purchases. Whether somebody still waits for one is kept on the phone, as in the app.
    private func launchAgain(){
        session.subscriptions=SubscriptionAccess(owner:session)
        session.subscriptions.observe()
    }
    /// launch() owns a separate session. It has no window of its own. If a
    /// completed case holds it, its StoreKit listener can receive the next
    /// case's approval and write a cookie to the same website data store.
    /// Keep the app's deinit path under test, including cancellation of
    /// Transaction.updates. Never stop the real host app's session here.
    private func endSimulatedLaunch() async {
        guard starting != nil else{return}
        watching=nil
        starting?.cancel()
        session?.subscriptions.cancel()
        await starting?.value
        starting=nil
        session?.subscriptions.cancel()
        weak var oldSession:GraderSession?=session
        weak var oldListener:SubscriptionAccess?=session?.subscriptions
        session=nil
        // Let in-flight UI work release its last references on the main actor.
        for _ in 0..<120 {
            if oldSession==nil && oldListener==nil {
                print("PURCHASE launch released session and listener",name)
                return
            }
            try? await Task.sleep(for:.milliseconds(100))
        }
        XCTFail("Simulated launch survived its test. Session retained: \(oldSession != nil), listener retained: \(oldListener != nil)")
    }
    /// A real launch, on the same phone: a session of its own that begins the way the app begins it. It has the same website data and purchases,
    /// and nothing of what the run before kept in memory. `first` runs before the start.
    private func launch(_ route:String?=nil,link:URL?=nil,first:()->Void={}) async throws {
        try await until("the start before is over"){!self.access.busy}
        if starting != nil {
            // A case can simulate two launches on the same phone.
            await endSimulatedLaunch()
        } else {
            let last=session!
            last.subscriptions.cancel()
            last.subscriptions=SubscriptionAccess(owner:last)      // the real host stays in its window
            last.signedOut=true
        }
        let app=GraderSession()
        app.web.configuration.userContentController.add(try XCTUnwrap(Self.offTheBoard))
        session=app
        watch()
        first()
        if let link{app.openShared(link)}
        starting=Task{await app.start(route)}
    }
    private func watch(){
        let app=session!
        places=[]
        watching=app.$revision.dropFirst().sink{[weak self,weak app] _ in
            Task{@MainActor [weak self,weak app] in self?.places.append(app?.web.url?.absoluteString ?? "nothing")}
        }
    }
    /// The board came without a tap: no sheet, no sign-in, and our server was told that nobody asked.
    private func opensByItself(_ plan:String=PurchaseTests.monthly,after:Int) async throws {
        try await board(plan,after:after)
        XCTAssertEqual(MemberServer.ways.last,"open")
        XCTAssertFalse(session.showPlans || session.signingIn)
    }
    private func nothingOpened() async throws {
        let member=await session.memberCookie()
        XCTAssertNil(member)
        XCTAssertTrue(session.revision==0 && !session.showPlans && !session.signingIn && !access.busy && !access.purchased)
    }
    private func listed() async throws {
        try await until("the plan in the phone's own list"){
            let list=SubscriptionAccess.listed
            let there:Bool?=await within(6){await list(nil) != nil}
            return there==true
        }
    }
    /// After a sign-out: also after going to the background and coming back, although the phone still names the plan.
    private func staysOut() async throws {
        try await listed()
        XCTAssertTrue(session.signedOut && session.canUseApple)
        let revision=session.revision,asked=MemberServer.ways.count
        for _ in 0..<2 {await session.returned()}
        let member=await session.memberCookie()
        XCTAssertNil(member)
        XCTAssertTrue(session.revision==revision && MemberServer.ways.count==asked && !session.showPlans && !session.signingIn)
    }
    /// The website's own Sign out. Our server's answer to it is a stand-in, everything the app does is real.
    private func signOut() async throws {
        let server=SignOutServer(session)
        page=session.web
        page.stopLoading()
        page.navigationDelegate=server
        defer{if page.navigationDelegate===server{page.navigationDelegate=session}}
        _=page.loadSimulatedRequest(URLRequest(url:Site.publicRoot),responseHTML:"<!doctype html><title>Member page</title>")
        try await until("a page with Sign out"){await self.js("return document.title")=="Member page" && !self.page.isLoading}
        _=await js("setTimeout(()=>location.assign('/auth/logout'),0);return ''")
        try await until("the end of the sign-out"){server.answered && self.session.web !== self.page && self.session.canUseApple}
        let member=await session.memberCookie()
        XCTAssertNil(member)
    }
    private func noAppleSignIn(){
        SubscriptionAccess.syncPurchases={XCTFail("AppStore.sync() can bring up Apple's own sign-in. List \(ListLog.shared.words)")}
    }
    /// A member with a session and a finished purchase: the session and the number of the browser it is shown in.
    private func subscribed() async throws -> (String,Int) {
        noAppleSignIn()
        let before=session.revision
        try await tap(.monthly)
        try await board(Self.monthly,after:before)
        try await until("the board's page is over"){!self.access.busy && !self.session.web.isLoading}
        MemberServer.reset()
        let member=await session.memberCookie()
        return (try XCTUnwrap(member).value,session.revision)
    }
    private func loseSession() async {
        let cookies=session.web.configuration.websiteDataStore.httpCookieStore
        for cookie in await cookies.allCookies() where cookie.name=="cs2s" {await cookies.deleteCookie(cookie)}
    }
    /// Nobody is signed in, and a page of our own address is open. It only writes down what the app tells it.
    private func signedOutPage() async throws {
        try going()
        await loseSession()
        try await until("no sheet of ours"){self.session.presenter?.presentingViewController==nil && self.session.web.window != nil}
        page=session.web
        page.stopLoading()
        _=page.loadSimulatedRequest(URLRequest(url:Site.publicRoot),responseHTML:"""
            <!doctype html><title>Test page</title><body style="background:#0a0d11"><script>
            window.said=[];window.pgPurchase=function(m){window.said.push(m.state+(m.text?': '+m.text:''))};
            </script></body>
            """)
        try await until("the test page"){
            let own=await self.js("return String(Array.isArray(window.said) && window.pgDirect===1)")
            return own=="true" && !self.page.isLoading && !self.session.loading
        }
        let member=await session.memberCookie()
        XCTAssertNil(member)
    }
    /// Another page of ours takes the place of the one that asked, and does not listen.
    private func anotherPage() async throws {
        _=page.loadSimulatedRequest(URLRequest(url:Site.publicRoot),responseHTML:"<!doctype html><title>Another page</title>")
        try await until("the other page"){await self.js("return document.title")=="Another page" && !self.page.isLoading}
    }
    /// A plan bought earlier, and a phone that has no session of ours any more.
    private func boughtBefore(_ plan:AccessPlan) async throws {
        let before=session.revision
        try await tap(plan)
        try await board(plan.product,after:before)
        try await until("the first purchase is over"){!self.access.busy}
        access.cancel()
        launchAgain()
        try await signedOutPage()
        MemberServer.reset()
    }
    /// A purchase that waits for a parent. Gives the number to approve it with.
    private func askToBuy(_ plan:AccessPlan) async throws -> UInt {
        store.askToBuyEnabled=true
        try await tap(plan)
        try await over("pending: "+AccessIssue.pending.words(paid:false),awaitingApproval:true)
        XCTAssertTrue(MemberServer.ways.isEmpty,"There was an exchange before approval. "+progressNote)
        let order=try XCTUnwrap(store.allTransactions().last)
        XCTAssertEqual(order.productIdentifier,plan.product)
        XCTAssertEqual(order.state,.deferred)
        return order.identifier
    }
    /// The app's sign-in, as the Home Screen shortcut opens it. Our stand-in server never answers it with a Whop page, so it stays in its first step.
    private func openSignIn() async throws {
        await session.quickAction("board")
        XCTAssertTrue(session.signingIn && !access.busy)
    }
    /// The same from the page's own sign-in link. A link, because before iOS 18.6 the app takes nothing else for the page's own.
    private func signInFromThePage() async throws {
        _=await js("""
            const link=document.createElement('a');
            link.href='/auth/login';link.textContent='Sign in';
            document.body.append(link);
            setTimeout(()=>link.click(),0);
            return '';
            """)
        try await until("the sign-in"){self.session.signingIn}
        XCTAssertFalse(access.busy)
    }
    private func js(_ body:String,_ values:[String:Any]=[:]) async -> String {
        (try? await page.callAsyncJavaScript(body,arguments:values,in:nil,contentWorld:.page)) as? String ?? ""
    }
    /// What the page was told, in order.
    private func heard() async -> [String] {
        guard page != nil else{return []}
        let text=await js("return JSON.stringify(window.said || [])")
        return (try? JSONDecoder().decode([String].self,from:Data(text.utf8))) ?? []
    }
    /// The page's Subscribe button, over the page's own bridge to the app.
    private func tap(_ plan:AccessPlan,times:Int=1) async throws {
        try await until("the last attempt is over"){!self.access.busy}
        _=await js("window.said.length=0; return ''")
        // As on the page, the gesture and its action leave WebKit in one event.
        // A busy simulator can spend the entire tap window waiting to run JS.
        await post(plan,times:times,gesture:true)
    }
    /// Ends a simulated error. Set to nil instead, the test store of iOS 26.2 fails every later purchase with StoreKitError.unknown.
    private func storeSellsAgain(){
        store.resetToDefaultState()
        store.disableDialogs=true
    }
    /// Keep the real cancellation when StoreKit supports it. On the two affected
    /// runtimes only, exercise our cancellation path at its existing test seam.
    /// Releasing the overrides before retry is part of the test: the second
    /// purchase still has to reach StoreKit and deliver a single monthly plan.
    private func withCancelledPurchase(_ name:String,exercise:@MainActor (Bool) async throws -> Void) async throws {
        let os=ProcessInfo.processInfo.operatingSystemVersion
        let real=try await storeSimulatesErrors(rejectUnexpected:true)
        let sale=SubscriptionAccess.sale,sync=SubscriptionAccess.syncPurchases
        defer {
            SubscriptionAccess.sale=sale
            SubscriptionAccess.syncPurchases=sync
            storeSellsAgain()
        }
        if real {
            try await store.setSimulatedError(.generic(.userCancelled),forAPI:.purchase)
        } else {
            guard os.majorVersion==27 && (os.minorVersion==0 || os.minorVersion==1) else {
                XCTFail("Unexpected cancellation simulation failure on this iOS")
                return
            }
            guard store.allTransactions().isEmpty else {
                XCTFail("StoreKit delivered a transaction while checking cancellation")
                return
            }
            print("PURCHASE CONTROLLED CANCEL \(name) iOS \(UIDevice.current.systemVersion)")
            SubscriptionAccess.sale={_ in .userCancelled}
        }
        try await exercise(real)
        XCTAssertEqual(bought,0)
        XCTAssertTrue(MemberServer.orders.isEmpty)
    }
    /// The test store of iOS 27.0 and 27.1 answers a simulated error with one of its own (ASDServerErrorDomain 907). Asked here without the app.
    private func storeSimulatesErrors(rejectUnexpected:Bool=false) async throws -> Bool {
        let ids=[Self.monthly]
        let plans:[Product]?=await within(18){try? await Product.products(for:ids)}
        let item=try XCTUnwrap(plans?.first,"The local store did not return the monthly plan")
        try await store.setSimulatedError(.generic(.userCancelled),forAPI:.purchase)
        defer {storeSellsAgain()}
        var honoured=false
        do {
            if case .userCancelled=try await item.purchase(){honoured=true}
            else if rejectUnexpected{XCTFail("The cancellation probe returned a different purchase state")}
        }
        catch StoreKitError.userCancelled {honoured=true}
        catch StoreKitError.unknown {print("PURCHASE STORE iOS \(UIDevice.current.systemVersion) a simulated cancel came back as unknown")}
        catch {
            if rejectUnexpected {throw error}
            print("PURCHASE STORE iOS \(UIDevice.current.systemVersion) a simulated cancel came back as \(error)")
        }
        return honoured
    }
    /// Says nothing about the app where the test store cannot do its part: skipped, and counted as skipped.
    private func needsSimulatedErrors() async throws {
        let works=try await storeSimulatesErrors()
        try XCTSkipUnless(works,"the test store of this iOS has no simulated errors")
    }
    /// Only a note in the log, nothing waits for it and nothing is decided by it: the list of a case ends without a plan, or not in six seconds. What
    /// do Apple's real list, its last record of our two plans and its unfinished sales say then? scripts/purchases.sh counts the "PURCHASE STORE" lines.
    private static func compared(_ first:String,_ since:Date) async {
        let ids=[monthly,yearly]
        // A sale just before the question is named as one: "none" was written for it until Dec 27.
        @Sendable func word(_ t:StoreKit.Transaction)->String? {
            guard ids.contains(t.productID),t.revocationDate==nil,!t.isUpgraded,(t.expirationDate ?? .distantPast)>Date() else{return nil}
            return t.purchaseDate<since.addingTimeInterval(-1) ? "running plan":"plan sold just now"
        }
        let real:Bool?=await within(6){await SubscriptionAccess.listed(nil) != nil}
        let last:String?=await within(6){
            for id in ids {
                if case .verified(let t)?=await StoreKit.Transaction.latest(for:id),let plan=word(t){return plan}
            }
            return "none"
        }
        let open:String?=await within(6){
            for await item in StoreKit.Transaction.unfinished {
                if case .verified(let t)=item,let plan=word(t){return plan}
            }
            return "none"
        }
        print("PURCHASE STORE iOS \(UIDevice.current.systemVersion) \(first) list, asked again: \(real.map{$0 ? "plan":"none"} ?? "no answer"), latest: \(last ?? "no answer"), unfinished: \(open ?? "no answer")")
    }
    /// The same list, and what it answers is written down for the note of a failure.
    private static func noted(_ list:@escaping @Sendable (UInt64?) async -> SubscriptionAccess.Proof?) -> @Sendable (UInt64?) async -> SubscriptionAccess.Proof? {
        return {passed in
            let question=ListLog.shared.asked(),since=Date()
            let silence=Task{
                try await Task.sleep(for:.seconds(6))
                await compared("silent",since)
            }
            defer{silence.cancel()}
            let plan=await list(passed)
            ListLog.shared.heard(question,plan==nil ? "empty":"plan")
            if plan==nil,passed==nil{Task{await compared("empty",since)}}
            return plan
        }
    }
    /// The phone's list answers at once, without the plan that runs, until the test says otherwise.
    private func leavesPlanOut(){
        Self.leftOut=true
        SubscriptionAccess.entitlement=Self.noted{passed in
            let out=await MainActor.run{PurchaseTests.leftOut}
            if out{return nil}
            return await SubscriptionAccess.listed(passed)
        }
    }
    private func appleIsSilent(){
        SubscriptionAccess.entitlement=Self.noted{_ in
            try? await Task.sleep(for:.seconds(3600))
            return nil
        }
    }
    private func slowList(silent:Int,_ answer:@escaping @Sendable (UInt64?) async -> SubscriptionAccess.Proof?) -> SlowList {
        let list=SlowList(silent:silent,answer)
        SubscriptionAccess.entitlement=Self.noted{passed in await list.ask(passed)}
        return list
    }
    private func post(_ action:String) async {
        _=await js("window.webkit.messageHandlers.pgPurchase.postMessage({action:action,next:'/#/board?welcome=1&sports=&apps=&focus=board'}); return ''",["action":action])
    }
    private func post(_ plan:AccessPlan,times:Int=1,gesture:Bool=false) async {
        _=await js("""
            const handlers=window.webkit.messageHandlers;
            if (gesture) handlers[bridge].postMessage({action:'gesture'});
            for (let i=0;i<times;i++) handlers.pgPurchase.postMessage({
                action:'subscribe',plan:plan,next:'/#/board?welcome=1&sports=&apps=&focus=board'
            });
            return '';
            """,["plan":plan.rawValue,"times":times,"gesture":gesture,"bridge":PhoneBridge.name])
    }
    /// Our own purchase screen, open with both plans.
    private func sheet(_ plan:AccessPlan) async throws {
        session.appleAction("subscribe",plan:plan.rawValue)
        try await until("our own sheet with both plans"){
            self.access.products.count==2 && !self.access.loadingPlans && self.session.presenter?.presentingViewController != nil
        }
        XCTAssertEqual(access.plan,plan)
        XCTAssertNil(access.issue)
    }
    /// The attempt ended without a board: the page has words for it, and its button works again.
    private func over(_ words:String?,awaitingApproval:Bool=false) async throws {
        try await until("words at the end"){
            // Surface an unexpected exchange even if the page is leaving.
            if awaitingApproval && !MemberServer.ways.isEmpty{return true}
            let last=await self.heard().last ?? ""
            return (last=="cancelled" || last.hasPrefix("failed: ") || last.hasPrefix("pending: ")) && !self.access.busy
        }
        if awaitingApproval {
            XCTAssertTrue(MemberServer.ways.isEmpty,"Unexpected exchange while waiting for approval. "+progressNote)
        }
        let replies=await heard()
        let last=replies.last ?? ""
        if let words{XCTAssertEqual(last,words,"States \(replies.map{$0.prefix(12)}). \(progressNote)")}
        if last != "cancelled"{XCTAssertGreaterThan(last.count,30)}          // closed by the person: the page has its own words for that
        let member=await session.memberCookie()
        XCTAssertNil(member)
    }
    /// The plan reached our server, the phone holds the session it answered with, and the app left the page for the board.
    private func board(_ plan:String,after:Int) async throws {
        try await until("the board"){
            let member=await self.session.memberCookie()
            return member?.value.hasPrefix("apple.test-")==true && self.session.revision>after && !self.access.busy
        }
        XCTAssertFalse(session.showPlans)
        XCTAssertFalse(MemberServer.orders.isEmpty)
        for order in MemberServer.orders {
            XCTAssertEqual(order.plan,plan)
            XCTAssertEqual(order.store,"Xcode")
        }
    }
    /// Plans sold in the test store, whatever the app thinks.
    private var bought:Int {store.allTransactions().filter{$0.state == .purchased}.count}
    private static func unfinished() async -> Int? {
        // A silent enumeration is not proof that the queue is empty.
        await within(6){
            var n=0
            for await _ in StoreKit.Transaction.unfinished{n+=1}
            return n
        }
    }
    /// No purchase identifiers or session values in a failure report.
    private var progressNote:String {
        let states=(store?.allTransactions() ?? []).map{String(describing:$0.state)}
        guard let session else{return "No session. Store states \(states)"}
        return "Revision \(session.revision), server exchanges \(MemberServer.orders.count), asked \(MemberServer.ways), list \(ListLog.shared.words), sheet \(session.showPlans), presented \(session.presenter?.presentingViewController != nil), opens by itself \(PhoneSignIn.automatic), busy \(access.busy), unanswered \(access.unanswered), stage \(String(describing:access.stage)), issue \(String(describing:access.issue)), readiness \(MemberServer.questions), denials \(MemberServer.denials), store \(states)"
    }
    /// Simulators before iOS 26 run several times slower on GitHub's Macs.
    nonisolated private static let patience:Double={if #available(iOS 26,*){return 45};return 150}()
    /// A case that has failed ends here, before it touches a session that is gone by now: that stopped the app (iOS 18.6, Dec 27).
    private func going() throws {if over{throw TooSlow(what:"the case is over")}}
    private func until(_ what:String,seconds:Double=PurchaseTests.patience,_ ready:@MainActor () async -> Bool) async throws {
        let end=Date().addingTimeInterval(seconds)
        while Date()<end {
            try going()
            if await ready(){return}
            try await Task.sleep(for:.milliseconds(100))
        }
        let told=await heard()
        XCTFail("Waited \(Int(seconds)) s for: \(what). Page \(told). Opens by itself \(PhoneSignIn.automatic). \(progressNote)")
        throw TooSlow(what:what)
    }
}
