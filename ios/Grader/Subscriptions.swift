import Foundation
import SwiftUI
import StoreKit

private final class FirstAnswer<Answer:Sendable>:@unchecked Sendable {
    private let lock=NSLock()
    private var waiting:CheckedContinuation<Answer?,Never>?
    init(_ waiting:CheckedContinuation<Answer?,Never>){self.waiting=waiting}
    /// False: something else was first.
    @discardableResult func give(_ answer:Answer?)->Bool {
        lock.lock()
        let open=waiting
        waiting=nil
        lock.unlock()
        open?.resume(returning:answer)
        return open != nil
    }
}
/// Apple's answer, or nothing after this many seconds. Some of its calls can wait for a network that is not there.
func within<Answer:Sendable>(_ seconds:Int,_ ask:@escaping @Sendable () async -> Answer?) async -> Answer? {
    await waitFor(seconds,ask,late:{(_:Answer) in})
}
/// The same. An answer that comes after the limit goes to `late`.
func waitFor<Answer:Sendable>(_ seconds:Int,_ ask:@escaping @Sendable () async -> Answer?,late:@escaping @Sendable (Answer) async -> Void) async -> Answer? {
    await withCheckedContinuation{(waiting:CheckedContinuation<Answer?,Never>) in
        let once=FirstAnswer(waiting)
        Task{
            let answer=await ask()
            if !once.give(answer),let answer{await late(answer)}
        }
        Task{
            try? await Task.sleep(for:.seconds(seconds))
            once.give(nil)
        }
    }
}

/// Our server is busy and names the seconds to stay away. For everybody who waits it is a failed delivery like any other.
private struct Later:Error {let seconds:TimeInterval}

// Never expose a signed transaction or session cookie to JavaScript, logs or shared caches.
enum AppleMemberAPI {
    static func environment(_ value:AppStore.Environment)->String {
        if value == .production{return "Production"}
        if value == .sandbox{return "Sandbox"}
#if DEBUG && targetEnvironment(simulator)
        if value == .xcode{return "Sandbox"}         // a purchase of Tests/PurchaseTests.swift
#endif
        return "Unknown"
    }
    // Asked right before Apple's confirmation: is our server taking purchases of this store? Gives how far the phone's clock is behind the
    // server's, nothing if the server names no time.
    static func checkReady() async throws -> TimeInterval {
        let mine=Site.storeName(receipt:Bundle.main.appStoreReceiptURL?.lastPathComponent)
        guard let base=Site.purchaseRoot(environment:mine) else{throw AccessIssue.disabled}
        var origin=base.appendingPathComponent("auth/apple/status")
        if mine=="Sandbox" {origin.append(queryItems:[URLQueryItem(name:"environment",value:mine)])}
        let config=URLSessionConfiguration.ephemeral
        config.urlCache=nil;config.urlCredentialStorage=nil
        config.httpCookieStorage=nil;config.httpShouldSetCookies=false
        config.timeoutIntervalForResource=12
        let session=URLSession(configuration:config,delegate:FirstRedirect(),delegateQueue:nil)
        defer{session.invalidateAndCancel()}
        struct Status:Decodable {let ready:Bool;let environment:String?}
        guard let (data,response)=try? await session.data(from:origin),
              let http=response as? HTTPURLResponse,http.statusCode==200,
              let state=try? JSONDecoder().decode(Status.self,from:data) else{throw AccessIssue.unreachable}
        guard state.ready,state.environment==mine else{throw AccessIssue.disabled}
        let clock=DateFormatter()
        clock.locale=Locale(identifier:"en_US_POSIX");clock.timeZone=TimeZone(identifier:"GMT")
        clock.dateFormat="EEE, dd MMM yyyy HH:mm:ss zzz"
        return http.value(forHTTPHeaderField:"Date").flatMap(clock.date(from:))?.timeIntervalSinceNow ?? 0
    }
    /// `opening`: the app found this plan by itself and nobody tapped. An account its member has deleted does not come back that way.
    static func exchange(_ transaction:String, environment:String, renewing:HTTPCookie?=nil, opening:Bool=false) async throws -> HTTPCookie {
        // The store is the one named in the purchase record StoreKit verified. The server checks that record again.
        // Nothing else may stand between a paid subscription and its board.
        guard let base=Site.purchaseRoot(environment:environment) else{throw AccessIssue.verification}
        let origin=base.appendingPathComponent("auth/apple/purchase")
        let config=URLSessionConfiguration.ephemeral
        config.urlCache=nil;config.urlCredentialStorage=nil
        config.httpCookieStorage=nil;config.httpShouldSetCookies=false
        config.timeoutIntervalForResource=25
        let session=URLSession(configuration:config,delegate:FirstRedirect(),delegateQueue:nil)
        defer{session.invalidateAndCancel()}
        var request=URLRequest(url:origin,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:20)
        request.httpMethod="POST"
        // Only a silent renewal carries the session being renewed. This URL is first-party,
        // HTTPS and nonredirecting. Deliberate purchases and restores remain cookie-free.
        if let old=renewing {
            guard origin.scheme=="https",origin.host==old.domain,old.name=="cs2s",old.path=="/",
                  old.isHTTPOnly,old.isSecure,old.value.hasPrefix("apple."),
                  let header=HTTPCookie.requestHeaderFields(with:[old])["Cookie"] else{throw AccessIssue.conflict}
            request.setValue("1",forHTTPHeaderField:"X-PropGrader-Renew")
            request.setValue(header,forHTTPHeaderField:"Cookie")
        } else if opening {request.setValue("1",forHTTPHeaderField:"X-PropGrader-Open")}
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.httpBody=try JSONEncoder().encode(["transaction":transaction])
        let (data,response)=try await session.data(for:request)
        guard let http=response as? HTTPURLResponse,http.url==origin else{throw AccessIssue.delivery}
        // Our server's own refusal, after it asked Apple. The same number from anything else on the way says nothing about the plan.
        struct Refusal:Decodable {let error:String;let reason:String?}
        if http.statusCode==409,renewing != nil{throw AccessIssue.conflict}
        if http.statusCode==403,let no=try? JSONDecoder().decode(Refusal.self,from:data),no.error=="not_entitled" {
            if no.reason=="billing_retry"{throw AccessIssue.billing}
            if no.reason=="account_deleted"{throw AccessIssue.verification}          // the plan runs: a tap on Restore still opens it
            if renewing != nil && no.reason != "renewal_ended"{throw AccessIssue.delivery}
            throw AccessIssue.ended
        }
        if [429,503].contains(http.statusCode),let text=http.value(forHTTPHeaderField:"Retry-After"),let wait=Double(text),wait>0 {
            throw Later(seconds:min(wait,3600))
        }
        struct Grant:Decodable {let ok:Bool;let renewed:Bool?}
        guard http.statusCode==200,let grant=try? JSONDecoder().decode(Grant.self,from:data),grant.ok,
              renewing==nil || grant.renewed==true,
              let header=http.value(forHTTPHeaderField:"Set-Cookie"),
              let cookie=HTTPCookie.cookies(withResponseHeaderFields:["Set-Cookie":header],for:origin).first,
              cookie.domain==base.host,cookie.path=="/",cookie.name=="cs2s",
              cookie.value.hasPrefix("apple."),cookie.isHTTPOnly,cookie.isSecure,
              (cookie.expiresDate ?? .distantFuture)>Date() else{throw AccessIssue.delivery}
        return cookie
    }
}

/// Apple's other records of a plan, asked beside its list. The first of them that names one counts, and nobody waits for the rest.
@MainActor private final class OtherRecords {
    private var found:SubscriptionAccess.Proof?,open=0
    func ask(_ record:@escaping SubscriptionAccess.Record) {
        open+=1
        Task{
            let proof=await record()
            if found==nil{found=proof}
            open-=1
        }
    }
    /// What has come so far. With seconds: up to that long for an answer, less as soon as all have come.
    func plan(within seconds:TimeInterval=0,_ runs:@MainActor (SubscriptionAccess.Proof)->Bool) async -> SubscriptionAccess.Proof? {
        let end=Date().addingTimeInterval(seconds)
        while found==nil,open>0,Date()<end,!Task.isCancelled {try? await Task.sleep(for:.milliseconds(20))}
        guard let found,runs(found) else{return nil}
        return found
    }
}

@MainActor final class SubscriptionAccess:ObservableObject {
    private static let ids=AccessPlan.allCases.map(\.product)
    @Published var products:[Product]=[]
    @Published var plan=AccessPlan.monthly
    @Published var busy=false
    @Published var stage:PurchaseState?
    @Published var issue:AccessIssue?
    @Published var loadingPlans=false
    @Published private(set) var checkingApproval=false
    @Published var purchased=false
    weak var owner:GraderSession?
    private(set) var operation=UUID()
    private var destination:URL?
    private var restoreRequested=false
    private var observing:Task<Void,Never>?
    private var lastRefresh:Date?
    private var refreshing=false
    private var asker:PageTicket?            // the page that asked last for a direct purchase: the only one that hears about it
    private var sold:UUID?                   // the last attempt that Apple said yes to, also if it was over here by then
    private var refused:UInt64?              // the purchase record our server turned down: it does not stand in the way of a new purchase
    private var arrived:Proof?               // the last plan Apple named or sold here, until it has opened the board
    private var tried:UInt64?                // the purchase record our server was asked about last
    private var sure:(id:UInt64,at:Date,delayed:Bool)?    // the purchase record Apple sold in this run of the app
    private var behind:TimeInterval=0        // how far the phone's clock is behind our server's, as far as known
    private var again:Task<Void,Never>?
    private var byItself=false               // what the app is busy with now is its own look: nobody has tapped for it
    private var turned:UInt64?               // the purchase record our server said no to when the app asked by itself: not again in this run
    private var unheard=false                // the app was opened without a session, and no plan has opened the board yet. A tap does not end that
    private var looking=false                // the app's own question to Apple's list is under way
    private var silent=false                 // and the last one had no answer
    private var misses=0                     // so often in a row our server had no answer when the app asked it by itself
    private var rest=Date.distantPast        // and until then it is not asked that way again
    private var over:UInt64?                 // the purchase record whose end the member has been shown
    /// Apple has been asked to sell and has not answered. That outlives the attempt: nothing else is sold until Apple answers or the app starts
    /// anew, whatever is closed or opened meanwhile. `late`: a minute has gone by. `sent`: the plan our server was asked about because of it.
    private struct Order {let op:UUID;let at:Date;var late=false;var sent:UInt64?}
    @Published private var order:Order?
    private var watching:Task<Void,Never>?
    private var claiming=false
    /// Seconds: Apple's list is asked that often while its answer is out, a purchase may still answer so long after Apple has named the plan, and
    /// after so long nobody has to wait for it.
    static var wait=(look:10.0,more:5.0,free:60.0)
    /// The purchase itself. The purchase tests keep Apple's answer back here.
    static var sale:@MainActor (@MainActor () async throws -> Product.PurchaseResult) async throws -> Product.PurchaseResult={try await $0()}
    /// No answer for a minute, or its attempt is over: whether Apple has sold anything is not known. It is once Apple's own record names the sale.
    var unanswered:Bool {order.map{($0.late || $0.op != operation) && sold != $0.op} ?? false}
    /// Everything but buying works, also under a purchase that does not answer.
    var unlocked:Bool {!busy || stage == .confirm && unanswered}
    /// So long our server may call a plan ended that Apple sold here: Apple's own answer to it can come late.
    static var grace:TimeInterval=600
    /// An approval our server could not take is asked again after so many seconds, and whenever the app is opened. So is Apple's list for a phone
    /// without a session, and there the last pause goes on for as long as the signed-out page is open.
    static var pauses:[TimeInterval]=[10,10,20,20,30]
    /// Our server's word about a plan, a deleted account among them. The looks end with it: from then on only an opening of the app takes one.
    private static let refusals:[AccessIssue]=[.ended,.billing,.verification]
    /// Apple's list is on the phone, our server is not. After the first six questions without an answer it gets more and more time between two
    /// of the app's own, up to five minutes, also when the app is opened again.
    static func rest(after misses:Int)->TimeInterval {misses<6 ? 0:min(300,Double(60<<min(misses-6,3)))}
    private func missed(_ error:Error) {
        if (error as? URLError)?.code == .notConnectedToInternet{return}          // it never left the phone
        misses+=1
        rest=Date().addingTimeInterval(max(Self.rest(after:misses),(error as? Later)?.seconds ?? 0))
    }
    private static let awaitingKey="pg.apple.awaiting"
    /// This person went to Apple's payment sheet and has no board yet. Apple can sell the plan after that sheet has closed: approval by a
    /// parent, a bank's own check, the app closed in between. Kept across launches and while the sign-in is open, given up when somebody
    /// has signed in or out.
    private var awaiting:Bool {
        get{UserDefaults.standard.bool(forKey:Self.awaitingKey)}
        set{UserDefaults.standard.set(newValue,forKey:Self.awaitingKey)}
    }
    init(owner:GraderSession){self.owner=owner}
    deinit { observing?.cancel();again?.cancel();watching?.cancel() }

    /// Another person from here on.
    func cancel() {
        stop()
        awaiting=false;destination=nil;arrived=nil;sure=nil;refused=nil;tried=nil;turned=nil;over=nil
        unheard=false;misses=0;rest = .distantPast
        again?.cancel()
    }
    /// Ends what the app is doing now. The person is still the same: a plan still on its way opens the board as well.
    func stop() {
        operation=UUID();busy=false;byItself=false;looking=false;lastRefresh=nil
        restoreRequested=false;loadingPlans=false;checkingApproval=false;asker=nil;stage=nil
    }
    /// Our own sheet was closed while the app was only looking something up: that ends here, and every button works again. What Apple's sheet
    /// or a paid plan is about goes on without our sheet.
    func left() {
        if letGo(){Task{[weak self] in await self?.collect()}}
        if busy,asker==nil,owner?.showPlans != true,stage != .confirm,stage != .opening{stop()}
        goOn()
    }
    /// Somebody goes on without Apple's answer, after a minute at the earliest. When it comes, it is taken like that of any attempt that is over:
    /// a sold plan opens the board. Never for silence alone.
    @discardableResult func letGo()->Bool {
        guard busy,stage == .confirm,unanswered else{return false}
        stop()
        return true
    }
    /// What the app is doing right now, for a page that asks while it is busy. Nothing if it is not.
    var now:PurchaseState? {PurchaseState.now(busy:busy,stage:stage)}
    /// Something a person asked for is going on. The app's own look for a plan does not hold up the page that is being read.
    var engaged:Bool {busy && !(byItself && asker==nil)}
    func words(_ issue:AccessIssue)->String {issue.words(paid:purchased,sent:awaiting)}
    /// A page asking again while busy only hears the status of its own
    /// request. Legacy pages have no attempt identifier.
    func answer(_ page:PageTicket) async {
        guard let now else{return}
        // The first request owns its confirmation. A second tap can't borrow
        // that confirmation, even when both actions came from the same tour.
        if let current=asker,current.attempt != nil,
           current.attempt != page.attempt || current.page != page.page {
            await owner?.tell(.cancelled,"",to:page)
            return
        }
        if owner?.showPlans==false{asker=page}
        await owner?.tell(now,"",to:page)
    }

    // The plans as Apple sells them now. The page shows these prices; a tap on it soon after buys these very products, without a second wait.
    private static var shelf:(at:Date,items:[Product])?
    private static func plans(fresh:Bool) async throws -> [Product] {
        if !fresh,let shelf,Date().timeIntervalSince(shelf.at)<1800{return shelf.items}
        let rows=try await Product.products(for:ids)
        let items=AccessPlan.allCases.compactMap{plan in rows.first{$0.id==plan.product && validPlan($0)}}
        if items.count==ids.count{shelf=(Date(),items)}
        return items
    }
    static func prices() async throws -> [String:String] {
        let items=try await plans(fresh:true)
        guard items.count==ids.count else{throw AccessIssue.unavailable}
        var result=[String:String]()
        for item in items {
            if let plan=AccessPlan(product:item.id){result[plan.rawValue]=item.displayPrice}
        }
        return result
    }
    private static func validPlan(_ p:Product)->Bool {
        guard let plan=AccessPlan(product:p.id),p.type == .autoRenewable,
              let period=p.subscription?.subscriptionPeriod else{return false}
        return period.value==1 && period.unit==(plan == .monthly ? .month:.year)
    }

    func prepare(destination:URL,restore:Bool,plan:AccessPlan?=nil,fromPage:Bool=false){
        // Simply reopening the sheet is not a new purchase request. Keep
        // the plan Apple is reviewing until a deliberate check or retry.
        let waiting = !fromPage && !restore && awaiting && issue == .pending
        stop()
        self.destination=destination
        if !waiting {self.plan=plan ?? .monthly}
        restoreRequested=restore
        issue=waiting ? .pending:nil
        purchased=false;products=[]
    }
    // An interrupted restore must not lead straight into checkout. The existing
    // proof and Apple's billing settings work independently of the price list.
    var needsRestore:Bool { !purchased && (unanswered && issue != .billing || issue?.wayOn(paid:false) == .restore) }
    static var sheetPlans:@Sendable () async -> [Product]? = {try? await SubscriptionAccess.plans(fresh:true)}
    static var syncPurchases:@Sendable () async throws -> Void = {try await AppStore.sync()}
    func start() async {
        if restoreRequested {
            let op=operation
            restoreRequested=false
            await Task{await restore()}.value          // not ended by the sheet that asked for it
            guard operation==op,owner?.showPlans==true else{return}
        }
        if purchased || issue == .billing || needsRestore{return}
        await load()
#if DEBUG && targetEnvironment(simulator)
        pose()
#endif
    }
    func load() async {
        let op=operation
        loadingPlans=true
        if issue == .unavailable{issue=nil}
        defer{if op==operation {loadingPlans=false}}
        let read=Self.sheetPlans
        let rows:[Product]=await within(8,read) ?? []
        guard op==operation else{return}
        products=rows
        if rows.contains(where:{$0.id==plan.product}){return}
        if let other=rows.first.flatMap({AccessPlan(product:$0.id)}){plan=other}
        else if issue==nil && !purchased{issue = .unavailable}
    }

#if DEBUG && targetEnvironment(simulator)
    /// Simulator pictures of the states nobody can reach without a purchase: --plans-state=yearly, unreachable, closed, billing, ended, unloaded, paid or opening.
    private func pose() {
        guard let name=ProcessInfo.processInfo.arguments.first(where:{$0.hasPrefix("--plans-state=")})?.dropFirst(14) else{return}
        switch name {
        case "yearly":plan = .yearly
        case "unreachable":plan = .yearly;issue = .unreachable
        case "closed":issue = .closed
        case "pending":plan = .yearly;issue = .pending
        case "billing":issue = .billing
        case "ended":issue = .ended
        case "unanswered":order=Order(op:operation,at:Date(),late:true);busy=true;stage = .confirm
        case "unloaded":products=[];issue = .unavailable
        case "paid":purchased=true;issue = .delivery
        case "opening":purchased=true
        default:break
        }
    }
#endif

    typealias Proof=VerificationResult<StoreKit.Transaction>
    /// The plan Apple lists for this account, without the one transaction that is passed over. On some phones Apple never ends this list.
    static let listed:@Sendable (UInt64?) async -> Proof? = {passed in
        for await proof in StoreKit.Transaction.currentEntitlements {
            if case .verified(let t)=proof,AccessPlan(product:t.productID) != nil,
               !t.isUpgraded,t.revocationDate==nil,t.id != passed {return proof}
        }
        return nil
    }
    /// The same plan from Apple's other records. The list can come back empty, or not at all, although a plan runs (iOS 18.6, Dec 27; reported
    /// for real phones as well). Each record is a question of its own, so one without an answer does not hold up the others.
    typealias Record=@Sendable () async -> Proof?
    static let kept:@Sendable (UInt64?) -> [Record] = {passed in
        let counts:@Sendable (Proof)->Bool={proof in
            guard case .verified(let t)=proof else{return false}
            return AccessPlan(product:t.productID) != nil && !t.isUpgraded && t.revocationDate==nil && t.id != passed && (t.expirationDate ?? .distantFuture)>Date()
        }
        var all:[Record]=AccessPlan.allCases.map{plan in
            let id=plan.product
            let sale:Record={
                guard let proof=await StoreKit.Transaction.latest(for:id),counts(proof) else{return nil}
                return proof
            }
            return sale
        }
        let open:Record={
            for await proof in StoreKit.Transaction.unfinished where counts(proof) {return proof}
            return nil
        }
        all.append(open)
        return all
    }
    static var records=kept                  // the purchase tests put other answers in its place
    /// Seconds from the tap on that a purchase leaves them for an answer. "No plan" is one too: with all of them in, the sheet comes at once.
    private static let hearing:TimeInterval=1
    private var tapped=Date.distantPast
    private func askOthers()->OtherRecords {
        let all=OtherRecords()
        for record in Self.records(refused) {all.ask(record)}
        return all
    }
    private func counts(_ proof:Proof)->Bool {
        guard case .verified(let t)=proof else{return false}
        return t.id != refused && running(t)
    }
    static var entitlement=listed            // the purchase tests put a list in its place that never answers
    static let asked:@Sendable (Product) async -> [Product.SubscriptionInfo.Status]? = {try? await $0.subscription?.status}
    static var statuses=asked                // the same for Apple's second list
    private enum Held:Sendable {case plan(Proof), nothing, silent}
    /// Asked with a limit, everywhere. Silence is not "no plan": nobody is signed out, told that there is no plan or left waiting because of it.
    /// `opening`: the app asks by itself because it was opened. Then an answer that comes after the limit still counts.
    private func latest(passing passed:UInt64?=nil,opening:UUID?=nil) async -> Held {
        let read=Self.entitlement
        let answer:Held?=await waitFor(6,{
            if let proof=await read(passed){return Held.plan(proof)}
            return Held.nothing
        },late:{[weak self] (held:Held) in
            if let opening{await self?.answered(held,op:opening)}
        })
        return answer ?? .silent
    }
    private func running(_ t:StoreKit.Transaction)->Bool {
        t.revocationDate==nil && !t.isUpgraded && (t.expirationDate ?? .distantFuture)>Date().addingTimeInterval(behind)
    }
    private func notice()->Proof? {
        guard let arrived,case .verified(let t)=arrived,t.id != refused,running(t) else{return nil}
        return arrived
    }
    /// What Apple has just named, else its list. A slow phone can leave the list without an answer long after the notice came.
    private func look(passing passed:UInt64?=nil,opening:UUID?=nil) async -> Held {
        if let known=notice(){return .plan(known)}
        let list=await latest(passing:passed,opening:opening)
        if case .plan=list{return list}
        if let known=notice(){return .plan(known)}          // it can come during the look
        return list
    }
    private func current() async -> Proof? {
        if case .plan(let known)=await look(passing:refused){return known}
        return nil
    }
    /// The plan this Apple Account already has. Asked before every purchase: nobody is sold a second one, also not while Apple still tries
    /// the card for the first.
    private func standing(_ item:Product) async throws -> Proof? {
        if let known=await current(){return known}
        let ask=Self.statuses
        let rows:[Product.SubscriptionInfo.Status]=await within(4){await ask(item)} ?? []
        let running=rows.first{($0.state == .subscribed || $0.state == .inGracePeriod) && $0.transaction.unsafePayloadValue.id != refused}
        if let running{return running.transaction}
        if rows.contains(where:{$0.state == .inBillingRetryPeriod}){throw AccessIssue.billing}
        return nil
    }
    /// Our server's session for this plan. The server asks Apple itself.
    private func ticket(_ proof:Proof, op:UUID, renewing:HTTPCookie?=nil, opening:Bool=false) async throws -> HTTPCookie {
        guard case .verified(let t)=proof,Self.ids.contains(t.productID),
              t.revocationDate==nil,!t.isUpgraded else{throw AccessIssue.verification}
        guard operation==op else{throw AccessIssue.interrupted}
        return try await AppleMemberAPI.exchange(proof.jwsRepresentation,environment:AppleMemberAPI.environment(t.environment),
                                                 renewing:renewing,opening:opening)
    }
    private func grant(_ proof:Proof, _ cookie:HTTPCookie, target:URL?, op:UUID, replacing:String?=nil) async throws {
        guard operation==op,let owner else{throw AccessIssue.interrupted}
        try await owner.installApple(cookie,destination:target,operation:op,replacing:replacing)
        if operation==op{lastRefresh=Date();awaiting=false;arrived=nil;sure=nil;unheard=false;misses=0;rest = .distantPast}
        guard case .verified(let t)=proof else{return}
        let _:Bool?=await within(6){
            await t.finish()
            return true
        }
    }
    /// The person hears that the plan is paid, then the board opens. `fresh`: Apple sold it just now, so that is heard at once. A plan that is
    /// only in the phone's own record may have ended or been refunded: our server is asked first, and nobody is called subscribed before.
    private func open(_ proof:Proof, fresh new:Bool, op:UUID, automatic:Bool=false, unasked:Bool=false) async throws {
        guard case .verified(let t)=proof else{throw AccessIssue.verification}
        let existing=await owner?.memberCookie()
        guard op==operation else{return}
        if unasked,existing != nil || owner?.mayOpen != true{return}
        if let existing,!existing.value.hasPrefix("apple."){throw AccessIssue.conflict}
        if new{sure=(t.id,Date(),false)}
        else if let order,sure?.id != t.id,bought(t,order) {          // found before Apple's own answer
            sold=order.op
            sure=(t.id,Date(),false)
        }
        let fresh=t.id==sure?.id && abs(sure?.at.timeIntervalSinceNow ?? 0)<Self.grace          // later on our server's word comes first again
        tried=t.id
        if fresh{await paid()}
        guard op==operation else{return}
        let cookie:HTTPCookie
        // Late approvals are delivered automatically. Like a silent renewal,
        // only the same verified subscription may replace an existing member.
        // A deliberate purchase or Restore remains a cookie-free exchange.
        do {cookie=try await ticket(proof,op:op,renewing:automatic ? existing:nil,opening:unasked)}
        catch {
            if unasked,(error as? AccessIssue).map({Self.refusals.contains($0)}) != true{missed(error)}
            guard op==operation else{return}
            let ended=(error as? AccessIssue) == .ended
            if !fresh {
                purchased=false              // nobody has confirmed it: no "You're subscribed"
                if ended {
                    refused=t.id;sure=nil
                    if case .verified(let last)?=arrived,last.id==t.id{arrived=nil}
                }
                throw error
            }
            if ended{
                // Keep the first negative answer tied to this sale. A newly sold
                // subscription can take time to appear at the verification server.
                sure?.delayed=true
                throw AccessIssue.verification
            }
            throw error
        }
        // An unsolicited lookup may be in flight when this iPhone's
        // owner switches to manual sign-in. A restore remains user-driven.
        guard op==operation,!unasked || owner?.mayOpen==true else{return}
        if !fresh{await paid()}
        guard op==operation,!unasked || owner?.mayOpen==true else{return}
        try await grant(proof,cookie,target:destination ?? Site.board(),op:op,replacing:existing?.value)
        UINotificationFeedbackGenerator().notificationOccurred(.success)
    }
    private func paid() async {
        purchased=true
        await say(.opening)
    }
    @discardableResult private func say(_ state:PurchaseState,_ text:String="") async -> Bool {
        stage=[.checking,.confirm,.opening].contains(state) ? state:nil
        guard let asker,let owner else{return false}
        return await owner.tell(state,text,to:asker)
    }
    /// After an attempt: the page that asked hears how it ended. If it is gone, our own sheet says it, and has the way to a paid board. Not
    /// for somebody who closed Apple's sheet: no second one comes up after that. `quiet`: nobody has tapped anything, so no sheet comes up.
    private func settle(_ op:UUID,quiet:Bool=false) async {
        guard op==operation else{return}
        if let issue {
            let state=issue.state(paid:purchased)
            let told=await say(state,state == .cancelled ? "":words(issue))
            if !told,!quiet,purchased || (asker != nil && state != .cancelled),op==operation {
                asker=nil                    // that page is gone. From here on it is our sheet's own, and closing it ends a look
                owner?.openPlans()
            }
        } else if !purchased {await say(.cancelled)}
    }
    /// Every attempt ends here. A plan Apple named too late for it, or one whose attempt was over here by then, opens now.
    private func after(_ op:UUID) async {
        if op==operation{await settle(op)}
        if op != operation || late{await collect()}
        goOn()
    }
    private var late:Bool {
        guard case .verified(let t)?=notice() else{return false}
        return t.id != tried
    }
    private func run(taken:Bool=false,_ action:@escaping (UUID,String?)async throws -> Void) async {
        guard taken || !busy else{return}
        let op=operation
        busy=true;issue=nil;stage = .checking
        defer{if op==operation{busy=false;stage=nil}}
        do {
            let prior=await owner?.memberCookie()
            guard PurchaseState.stillExpected(session:prior?.value) else{throw AccessIssue.conflict}
            guard op==operation else{return}
            try await action(op,prior?.value)
        } catch {
            if op==operation {
                let no=(error as? AccessIssue) ?? .delivery
                issue=no
                if Self.refusals.contains(no){unheard=false}
            }
        }
    }

    /// Records of plans that are long over or refunded and were never closed here (Gemini, Dec 25): Apple keeps naming them at every start.
    /// They open nothing, so they are closed. A plan that may still run is never touched.
    private static func tidy() async {
        for await item in StoreKit.Transaction.unfinished {
            let t=item.unsafePayloadValue
            guard ids.contains(t.productID) else{continue}
            if t.revocationDate != nil || (t.expirationDate ?? .distantFuture)<Date().addingTimeInterval(-3600){await t.finish()}
        }
    }

    // Two ways to say which screen Apple's sheet belongs to: the window's scene, or its view controller (iOS 18.2 and later). Builds 7 to 10
    // took the controller, and Apple answered "cancelled" on iOS 27.2. From the page it is the scene now (Gemini, Dec 25), and the tap after
    // a closed sheet takes the other way. Over our own sheet it stays the controller.
    private var other=false
    private func confirm(_ item:Product) async throws -> Product.PurchaseResult {
        let scenes=UIApplication.shared.connectedScenes.compactMap{$0 as? UIWindowScene}
        let scene=owner?.web.window?.windowScene ?? scenes.first{$0.activationState == .foregroundActive} ?? scenes.first
        if #available(iOS 18.2,*),let top=owner?.presenter,other || scene==nil || owner?.showPlans==true {return try await item.purchase(confirmIn:top)}
        if let scene{return try await item.purchase(confirmIn:scene)}
        return try await item.purchase()
    }
    private static func fault(_ error:Error)->AccessIssue? {
        if let store=error as? StoreKitError {
            switch store {
            case .userCancelled:return nil
            case .networkError:return .offline
            case .notAvailableInStorefront:return .notSold
            default:break
            }
        }
        if let refusal=error as? Product.PurchaseError {
            switch refusal {
            case .purchaseNotAllowed:return .notAllowed
            case .productUnavailable:return .notSold
            default:break
            }
        }
        return .refused((error as NSError).code)
    }
    /// A delayed price or readiness check must never open a new sale on a
    /// different page. A fresh sale and delivery of an existing plan are separate.
    private func requesting(_ page:PageTicket?,op:UUID)->Bool {
        guard op==operation,let owner,owner.canUseApple else{return false}
        guard let page else{return owner.showPlans}
        let current=owner.ticket
        return !owner.showPlans && page.web===owner.web && page.page==current.page
    }
    private func purchase(_ item:Product,op:UUID,prior:String?,page:PageTicket?=nil) async throws {
        // Asked at the same time as the list. The list and our server mostly take longer. If they are quick, Apple's sheet opened before a record
        // could name the plan (iOS 26.2, Dec 27): the records have until a second after the tap, and less as soon as all have answered.
        let others=askOthers()
        if let existing=try await standing(item) {
            if op==operation{try await open(existing,fresh:false,op:op)}
            return
        }
        guard op==operation else{return}
        // The list once more, beside the question to our server.
        let list=Self.entitlement,passed=refused
        others.ask{await list(passed)}
        var closed:Error?
        do {behind=try await AppleMemberAPI.checkReady()}
        catch {closed=error}
        // An earlier purchase may have been approved during this question, and observe() passes over it while the app is busy. Whatever our
        // server said: that plan opens the board, and Apple's sheet stays shut.
        if awaiting,let found=await current() {
            if op==operation{try await open(found,fresh:false,op:op)}
            return
        }
        guard op==operation else{return}
        if let known=await others.plan(within:tapped.addingTimeInterval(Self.hearing).timeIntervalSinceNow,counts) {
            if op==operation{try await open(known,fresh:false,op:op)}
            return
        }
        guard op==operation else{return}
        if let closed{throw closed}
        guard requesting(page,op:op),let owner else{return}
        guard order==nil else{throw AccessIssue.unanswered}          // never a second sale beside one that Apple has not answered
        let heard=await say(.confirm)
        guard page==nil || heard,requesting(page,op:op) else{return}
        let active=await owner.memberCookie()
        guard requesting(page,op:op) else{return}
        guard active?.value==prior else{throw AccessIssue.conflict}
        let last=await others.plan(counts)
        guard requesting(page,op:op) else{return}
        if let known=notice() ?? last {      // named in the last moment
            await say(.checking)
            if op==operation{try await open(known,fresh:false,op:op)}
            return
        }
        awaiting=true
        let asked=Date().addingTimeInterval(behind)          // by our server's clock, so a phone that is hours off is no problem
        var outcome:Product.PurchaseResult?
        var fault:AccessIssue?
        order=Order(op:op,at:asked)
        watch(op)
        do {outcome=try await Self.sale{[self] in try await confirm(item)}}
        catch {fault=Self.fault(error)}
        order=nil
        watching?.cancel()
        // Apple also says yes by handing back a plan it holds already. One our server has just turned down is not a new sale, and neither is
        // one from before this tap, when the phone's own look for it came to nothing: our server is asked before anybody is called subscribed.
        var fresh=false
        if case .success(.verified(let t))?=outcome {
            fresh=t.id != refused && t.purchaseDate>=asked.addingTimeInterval(-3)
            if t.id != refused{sold=op}
            if t.id != refused,awaiting,case .success(let proof)?=outcome {
                arrived=proof
                if fresh,op != operation,sure?.id != t.id{sure=(t.id,Date(),false)}          // the attempt is over: collect() opens it
            }
        }
        guard op==operation else {
            if issue == .unanswered{issue=nil}
            if sold != op,owner.showPlans,products.isEmpty,!busy{await load()}          // our sheet was open without the plans meanwhile
            return
        }
        switch outcome {
        case .success(let proof)?:
            stage = .checking                // Apple's sheet is gone: ours may be closed while our server is asked
            // Apple sold it, and this phone could not check the record that came with it. Before anybody is told so, Apple's other records are asked.
            if case .unverified=proof {
                let after=askOthers()
                after.ask{await list(passed)}
                let known=await after.plan(within:6,counts)
                guard op==operation else{return}
                if let known,case .verified(let t)=known {
                    sold=op
                    try await open(known,fresh:t.purchaseDate>=asked.addingTimeInterval(-3),op:op)
                    return
                }
            }
            try await open(proof,fresh:fresh,op:op)
        case .pending?:throw AccessIssue.pending
        default:
            other.toggle()
            // Closed or refused. A bank's check can send the person out of the app, and Apple then answers "cancelled" for a plan it did sell.
            stage = .checking                // Apple's sheet is gone: this is our own look again, and our sheet may be closed
            if let found=await current() {
                sold=op
                if op==operation{try await open(found,fresh:false,op:op)}
                return
            }
            throw fault ?? .closed
        }
    }
    /// Sold by the tap Apple still owes an answer for: not a plan that ran before it, not a renewal, not another family member's.
    private func bought(_ t:StoreKit.Transaction,_ order:Order)->Bool {
        t.ownershipType == .purchased && t.reason == .purchase && t.id != refused && running(t) && t.purchaseDate>=order.at.addingTimeInterval(-3)
    }
    /// Apple's sheet is up, or it is gone and its answer never comes. The phone's own list is asked meanwhile, and after a minute the way out opens.
    private func watch(_ op:UUID) {
        watching?.cancel()
        watching=Task{[weak self] in
            while true {
                try? await Task.sleep(for:.seconds(Self.wait.look))
                guard !Task.isCancelled,let self,self.order?.op==op,self.awaiting else{return}
                // A task of its own: Apple's answer ends these looks, but not a question to our server that is on its way.
                await Task{await self.claim()}.value
            }
        }
        Task{[weak self] in
            try? await Task.sleep(for:.seconds(Self.wait.free))
            guard let self,self.order?.op==op else{return}
            self.order?.late=true
        }
    }
    /// Apple's own signed record of a running plan is an answer as well, from its list or from its other records. The purchase gets a few seconds
    /// more to give its own, and then the plan opens the board, once. Nothing is bought here. A plan that ran before the tap opens it too, but
    /// without a word about a payment.
    private func claim() async {
        guard let asked=order,awaiting,!claiming,owner?.canUseApple==true,asked.op==operation ? stage == .confirm:!busy else{return}
        claiming=true
        defer{claiming=false}
        let others=askOthers()
        var named=await current()
        if named==nil{named=await others.plan(within:1,counts)}
        guard let proof=named,case .verified(let t)=proof,t.ownershipType == .purchased,running(t),order?.op==asked.op,asked.sent != t.id else{return}
        let end=Date().addingTimeInterval(Self.wait.more)
        while asked.op==operation,order?.op==asked.op,Date()<end {try? await Task.sleep(for:.milliseconds(100))}
        guard order?.op==asked.op,awaiting,t.id != refused,running(t),owner?.canUseApple==true,
              asked.op==operation ? stage == .confirm:!busy else{return}
        let new=bought(t,asked)
        order?.sent=t.id
        arrived=proof
        if asked.op==operation {
            if new{sold=asked.op}
            let page=new ? asker:nil
            stop()
            asker=page
            let next=operation
            await run{[self] op,_ in try await open(proof,fresh:new,op:op)}
            if !new,next==operation,issue != .billing{issue=nil}          // no word of an order Apple took
            await after(next)
        } else {
            let next=operation
            await collect(quiet:true)
            if !new,next==operation,!busy,issue != .billing{issue=nil}
        }
        if awaiting,notice() != nil{tryLater()}
    }
    /// From the native sheet.
    func buy() async {
        // A queued tap can arrive after the sheet has switched to account recovery.
        guard !busy,!loadingPlans,!purchased,!needsRestore,issue != .billing,
              owner?.showPlans==true,let item=products.first(where:{$0.id==plan.product}) else{return}
        let op=operation
        tapped=Date()
        await run{[self] op,prior in try await purchase(item,op:op,prior:prior)}
        await after(op)
    }
    /// From the page: no sheet of ours in between. Taken at once, so a second tap finds it busy.
    func buyFromPage(_ page:PageTicket,destination:URL,plan:AccessPlan) {
        prepare(destination:destination,restore:false,plan:plan,fromPage:true)
        busy=true;asker=page;tapped=Date()
        let op=operation
        Task{await direct(page,op:op)}
    }
    private func direct(_ page:PageTicket,op:UUID) async {
        var heard:Bool?
        if op==operation {
            stage = .checking
            heard=await owner?.purchaseReply(.checking,"",to:page)
        }
        var item:Product?
        if heard==true,op==operation {
            let known=await within(8){try? await Self.plans(fresh:false)}
            item=known?.first{$0.id==plan.product}
        }
        if op==operation {
            if let item {
                await run(taken:true){[self] op,prior in try await purchase(item,op:op,prior:prior,page:page)}
                await settle(op)
                if op==operation,late{await collect()}
            } else {
                // Only the same, still willing page may ask for a fallback.
                // A legacy page with no listener still gets the native sheet.
                var present=heard==nil
                if heard==true {present=await say(.cancelled)}
                if op==operation{
                    stage=nil;asker=nil;busy=false
                    if present,requesting(page,op:op){owner?.openPlans()}
                }
            }
        }
        // The sign-in was opened meanwhile, or somebody signed out. The page is told that nothing is going on any more, unless it has asked again.
        // Not after Apple's yes: "cancelled" would make it write that no payment is confirmed. collect() opens the board.
        if op != operation {
            if asker==nil{await owner?.tell(sold==op ? .opening:.cancelled,"",to:page)}
            await collect()
        }
        goOn()
    }
    /// A shortcut or a shared line: the place it names opens, if there is a plan for it. False: there is none, and Whop's sign-in may follow.
    func collectBeforeLogin(_ target:URL) async -> Bool {
        letGo()
        guard let owner,owner.canUseApple,awaiting || owner.mayOpen && !engaged else{return false}
        let before=owner.revision,op=operation
        if !awaiting{destination=target}
        await collect(launch:target,opened:true)
        // Coming back to the app may have begun the same look a moment earlier: then its end counts here.
        while byItself,op==operation,!Task.isCancelled {try? await Task.sleep(for:.milliseconds(50))}
        // A shared line stays on the screen meanwhile. Behind a shortcut Whop's sign-in opens now, and the looks wait until it has closed.
        goOn()
        // A successful delivery installed its own board. A failed delivery
        // with an actual proof now has its recovery sheet, or is tried again
        // by itself. Neither needs Whop.
        return before != owner.revision || op != operation || busy || owner.showPlans || !awaiting && arrived != nil
    }
    /// The sign-in has closed, or Apple answered an attempt that was over by then. Transaction.updates does not name such a plan a second
    /// time before the next launch, so it is looked up here. Signed in with Whop: another person, and nothing opens by itself any more.
    /// `opened`: the app has started or is on the screen again. Then nobody has to wait for a plan: somebody Apple knows as a subscriber never
    /// stands in front of the sales screens because this phone has lost its session. Not after a sign-out in this run, and only if there is no
    /// session at all. Only the phone's own list is asked, never AppStore.sync(), and nothing is said when nothing comes of it.
    /// `named`: the plan is in Apple's late answer to an earlier look, and the list is not asked again.
    func collect(again:Bool=false,quiet:Bool=false,launch:URL?=nil,opened:Bool=false,named:Proof?=nil) async {
        // The question is open from here on, also if somebody is faster than the look: an answer right after the limit counts, and so does a
        // plan the list leaves out at first. Not after our server's no.
        if opened,!awaiting,turned==nil,refused==nil,owner?.signedOut==false{unheard=true}
        guard !busy,let owner,owner.canUseApple else{return}
        let op=operation,waits=awaiting,before=misses
        guard waits || opened && owner.mayOpen && (launch != nil || !owner.paying) else{return}
        let session=await owner.memberCookie()?.value
        guard op==operation,!busy else{return}
        if launch != nil || !waits,session != nil {
            unheard=false                    // the signed-out page is gone
            return
        }
        guard PurchaseState.stillExpected(session:session) else{cancel();return}
        let held:Held
        if let named{held = .plan(named)}
        else if waits || launch != nil{held=await look(passing:refused,opening:waits ? nil:op)}
        else {
            // One at a time. The answer to the look under way is the answer to this one as well, unless there was none.
            if looking {
                while looking,op==operation,!Task.isCancelled{try? await Task.sleep(for:.milliseconds(50))}
                guard silent,op==operation,!Task.isCancelled,!busy,arrived==nil,owner.canUseApple,owner.mayOpen else{return}
            }
            looking=true
            held=await look(passing:refused,opening:op)
            if op==operation {
                looking=false
                if case .silent=held{silent=true}else{silent=false}
            }
        }
        guard op==operation else{return}
        guard awaiting==waits,!busy,owner.canUseApple else{return}
        guard case .plan(let found)=held,case .verified(let t)=found else{return}
        if !waits {
            // That look can take seconds: a session, our own sheet or another question to our server may have come meanwhile.
            let newer=await owner.memberCookie()
            guard newer==nil,t.id != turned,misses==before,Date()>=rest,op==operation,!busy,owner.canUseApple,owner.mayOpen,
                  launch != nil || !owner.paying else{return}
            arrived=found;asker=nil
        }
        if let target=launch ?? (waits ? nil:owner.web.url.flatMap(Site.sharedLine)){destination=target}
        byItself=quiet || !waits
        owner.hold(true)
        await run{[self] op,_ in try await open(found,fresh:false,op:op,automatic:true,unasked:!waits)}
        await settle(op,quiet:quiet || !waits)
        owner.hold(false)
        if op==operation{byItself=false}
        if !waits {
            guard op==operation else{return}
            if issue == .delivery {              // our server is starting anew: `arrived` keeps the plan for the next try
                if !again{tryLater()}
                return
            }
            arrived=nil
            if let issue,Self.refusals.contains(issue){turned=t.id}
            return
        }
        if launch != nil,op==operation,issue != nil{owner.openPlans()}
        // Our own sheet was closed during the question to our server, or Apple has named another plan: once more.
        if op != operation || late,!again{await collect(again:true,quiet:quiet)}
    }
    /// The app has started or is on the screen again. Apple's list can be silent then, or leave out a plan that runs: it is asked again after
    /// each of the pauses, while the signed-out page stays as it is. That ends with a board, with a sign-out and with our server's no.
    func reopen() async {
        if stage == .confirm{await claim()}
        await collect(quiet:true,opened:true)
        goOn()
    }
    /// The looks go on, from the first pause: after an opening that found no plan, and after a tap that came to nothing. A sign-in, our own
    /// sheet, the options or a checkout may still be in front: collect() leaves them alone. Not for a plan that is named already, which has its
    /// own tries, and not while an approval is awaited.
    func goOn() {
        guard unheard,arrived==nil,!awaiting,!busy else{return}
        tryLater()
    }
    /// Apple's list has answered an opening of the app after the limit. A plan counts until somebody has tapped, or the board has opened.
    private func answered(_ held:Held,op:UUID) async {
        guard unheard,op==operation,case .plan(let proof)=held else{return}
        await collect(quiet:true,opened:true,named:proof)
    }
    /// Apple has named a plan and our server could not take it, during a restart of it for example, or Apple's list has not answered. Nobody
    /// taps then: the person still reads that the approval is awaited, or has only opened the app. For somebody who has only opened it, a tap
    /// on a plan, Restore or a sign-in ends these tries, and goOn() begins new ones if Apple had named no plan. An approval that is awaited
    /// keeps its tries. The pauses run on while the phone sleeps, so none are left over: after hours there is one look, at once.
    private func tryLater() {
        let op=operation,waits=awaiting
        again?.cancel()
        again=Task{[weak self] in
            var n=0
            while true {
                let usual=Self.pauses
                // An approval that is awaited has these tries and no more.
                let next:TimeInterval? = n < usual.count ? usual[n]:(waits ? nil:usual.last)
                guard let pause=next else{return}
                n+=1
                try? await Task.sleep(for:.seconds(pause))
                guard !Task.isCancelled,let self,waits ? self.awaiting:self.operation==op,
                      self.arrived != nil || !waits && self.unheard else{return}
                // A plan that is named after a silence begins with all the pauses if our server cannot take it: collect() starts them anew.
                let known = !self.awaiting && self.arrived != nil
                // A task of its own: tries that begin anew end these, but not a question to our server that is on its way.
                // It begins a moment later, and a tap can come in between: the same question once more, right before the look.
                await Task{
                    guard waits ? self.awaiting:self.operation==op else{return}
                    await self.collect(again:known,quiet:true,opened:true)
                }.value
            }
        }
    }
    /// An unapproved request has no active entitlement yet. Keep waiting
    /// unless the customer explicitly asks to review plans after a decline.
    /// Use the same account checks as a delayed approval. Ordinary Restore
    /// remains a separate, deliberate request to sync with the App Store.
    func checkApproval(reviewPlans:Bool=false) async {
        guard let owner,owner.canUseApple,owner.showPlans,awaiting,
              !busy,!checkingApproval,!loadingPlans,!purchased,issue == .pending else{return}
        let op=operation
        checkingApproval=true
        defer{if operation==op{checkingApproval=false}}
        await collect(quiet:true)
        guard reviewPlans,operation==op,owner.canUseApple,owner.showPlans,awaiting,
              !busy,!purchased,issue == .pending else{return}
        // A late approval is still observed. Only a fresh Subscribe tap can buy.
        issue=nil
        await load()
    }
    private enum Sync:Sendable {case done, closed, failed}
    func restore() async {
        letGo()
        guard !busy else{return}
        let op=operation
        await run{[self] op,_ in
            // A plan this phone already knows opens at once. Only without one is Apple asked, which can bring up its sign-in: two minutes for that.
            let others=askOthers()
            var held=await look(passing:refused)
            guard op==operation else{return}
            if case .plan=held{}else if let known=await others.plan(within:1,counts){held = .plan(known)}
            guard op==operation else{return}
            if case .plan(let proof)=held {
                let delayedSale=sure?.delayed == true ? sure?.id:nil
                do {
                    try await open(proof,fresh:false,op:op)
                    return
                } catch AccessIssue.ended {
                    // A stale first transaction must not hide a newer one or prevent a sync.
                    // Only a definitive refusal permits this fallback. Never retry billing or network errors here.
                    guard op==operation,refused != nil else{throw AccessIssue.ended}
                    held=await look(passing:refused)
                    guard op==operation else{return}
                    // A second denial for the same sale after the grace period
                    // settles this attempt. Don't block it on another sign-in.
                    // A different local proof still wins. A later explicit
                    // Restore can sync normally and check with the server again.
                    if let delayedSale,delayedSale==refused {
                        switch held {
                        case .nothing:throw AccessIssue.ended
                        case .silent:throw AccessIssue.restoring
                        case .plan:break
                        }
                    }
                }
            }
            if case .plan=held{}else{
                let syncPurchases=Self.syncPurchases
                let sync:Sync?=await within(120){
                    do {
                        try await syncPurchases()
                        return Sync.done
                    }
                    catch StoreKitError.userCancelled {return Sync.closed}
                    catch {return Sync.failed}
                }
                guard op==operation else{return}
                if notice()==nil {
                    if sync == .closed{throw AccessIssue.restoreClosed}
                    guard sync == .done else{throw AccessIssue.restoring}
                }
                held=await look(passing:refused)
                guard op==operation else{return}
                // If Apple still lists only the earlier proof, allow one fresh server check
                // after a completed sync. No recursive restore, no second sync and no purchase.
                if case .nothing=held,refused != nil,sync == .done{
                    held=await latest()
                    guard op==operation else{return}
                }
            }
            switch held {
            case .plan(let proof):try await open(proof,fresh:false,op:op)
            case .nothing:purchased=false;throw AccessIssue.missing
            case .silent:throw AccessIssue.restoring
            }
        }
        await after(op)
    }
    func manage() {
        guard let scene=owner?.web.window?.windowScene else{return}
        Task {
            do {try await AppStore.showManageSubscriptions(in:scene)}
            catch {await UIApplication.shared.open(URL(string:"https://apps.apple.com/account/subscriptions")!)}
        }
    }
    func observe(){
        guard observing==nil else{return}
        Task{await Self.tidy()}              // beside the notices, which are not to wait for it
        observing=Task{[weak self] in
            for await change in StoreKit.Transaction.updates {
                guard let self,!Task.isCancelled else{return}
                guard case .verified(let t)=change,Self.ids.contains(t.productID) else{continue}
                // While the sign-in is open nothing can open: collect() looks again when it has closed.
                let expected=awaiting && t.id != refused && self.running(t)
                if expected{arrived=change}
                else if awaiting || !self.running(t),case .verified(let last)?=arrived,last.id==t.id{arrived=nil}          // refunded, replaced or over
                if expected && !busy && owner?.canUseApple==true {
                    // Apple also names a plan here that was sold long ago and never delivered: our server is asked before it is called paid.
                    let op=operation
                    await self.run{[self] op,_ in try await self.open(change,fresh:false,op:op,automatic:true)}
                    await self.after(op)
                } else {await self.refresh(force:true)}
                if expected,self.stage == .confirm{Task{[weak self] in await self?.claim()}}
                if expected,self.awaiting,self.notice() != nil{self.tryLater()}          // not open yet
            }
        }
    }
    // Do not silently replace a signed-out or Whop session. The server rechecks access too.
    // Nothing here ends a session. An empty list is no proof that the plan is over: a renewal can be on its way, Apple can still be trying the
    // card, and a slow phone can leave the list out. Our server asks Apple itself and has its own screens for a plan that ended or was not paid.
    func refresh(force:Bool=false) async {
        guard !busy,!refreshing,let owner else{return}
        refreshing=true
        defer{refreshing=false}
        let op=operation
        guard let old=await owner.memberCookie(),old.value.hasPrefix("apple."),op==operation else{return}
        if !force,let lastRefresh,Date().timeIntervalSince(lastRefresh)<300{return}
        guard case .plan(let proof)=await latest(),case .verified(let t)=proof else{return}
        do {
            let cookie=try await ticket(proof,op:op,renewing:old)
            try await grant(proof,cookie,target:nil,op:op,replacing:old.value)
            over=nil
        }
        catch AccessIssue.ended {            // said about this very session: its board is asked for anew, once
            if t.id != over,await owner.showEnded(old,operation:op){over=t.id}
        }
        catch { /* Preserve the existing server-checked cookie. */ }
    }
}

