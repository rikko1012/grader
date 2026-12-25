import Foundation
import SwiftUI
import StoreKit

enum AccessIssue:LocalizedError {
    case interrupted, conflict, unavailable, verification, missing, pending, delivery, disabled, unreachable, purchase(Int)
    var errorDescription:String? {
        switch self {
        case .conflict:return "Another membership is signed in. Sign out before switching to an Apple subscription."
        case .verification:return "We couldn't verify the subscription. Check your Apple Account and try Restore Purchases."
        case .interrupted:return "Your session changed. Reopen the app and restore your purchase."
        case .unavailable:return "Apple couldn't load plans. Check your connection and try again."
        case .missing:return "No active Prop Grader subscription was found on this Apple Account."
        case .pending:return "Awaiting approval from Apple. Access opens after the purchase is approved."
        case .disabled:return "New subscriptions are unavailable right now. No purchase was started."
        case .unreachable:return "Prop Grader didn't answer. Check your connection and tap Subscribe again. No purchase was started."
        case .purchase(let code):return "Apple couldn't finish this purchase (code \(code)). Check your Apple Account in Settings, then try again."
        case .delivery:return "Apple access hasn't connected yet. Use Restore Purchases to retry without buying again."
        }
    }
}

private final class FirstAnswer:@unchecked Sendable {
    private let lock=NSLock()
    private var waiting:CheckedContinuation<String?,Never>?
    init(_ waiting:CheckedContinuation<String?,Never>){self.waiting=waiting}
    func give(_ answer:String?){
        lock.lock()
        let open=waiting
        waiting=nil
        lock.unlock()
        open?.resume(returning:answer)
    }
}

// Never expose a signed transaction or session cookie to JavaScript, logs or shared caches.
private enum AppleMemberAPI {
    static func environment(_ value:AppStore.Environment)->String {
        if value == .production{return "Production"}
        if value == .sandbox{return "Sandbox"}
        return "Unknown"
    }
    // Apple's word on the app itself, or nothing within three seconds. Unverified is good enough: see Site.storeName.
    private static func appleSays() async -> String? {
        await withCheckedContinuation{(waiting:CheckedContinuation<String?,Never>) in
            let once=FirstAnswer(waiting)
            Task{
                switch try? await AppTransaction.shared {
                case .verified(let app)?:once.give(environment(app.environment))
                case .unverified(let app,_)?:once.give(environment(app.environment))
                case nil:once.give(nil)
                }
            }
            Task{
                try? await Task.sleep(for:.seconds(3))
                once.give(nil)
            }
        }
    }
    // Asked right before Apple's confirmation: is our server taking purchases of this store?
    static func checkReady() async throws {
        let mine=Site.storeName(apple:await appleSays(),receipt:Bundle.main.appStoreReceiptURL?.lastPathComponent)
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
    }
    static func exchange(_ transaction:String, environment:String) async throws -> HTTPCookie {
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
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.httpBody=try JSONEncoder().encode(["transaction":transaction])
        let (data,response)=try await session.data(for:request)
        guard let http=response as? HTTPURLResponse,http.url==origin else{throw AccessIssue.delivery}
        if http.statusCode==403{throw AccessIssue.verification}
        struct Grant:Decodable {let ok:Bool}
        guard http.statusCode==200,(try? JSONDecoder().decode(Grant.self,from:data))?.ok==true,
              let header=http.value(forHTTPHeaderField:"Set-Cookie"),
              let cookie=HTTPCookie.cookies(withResponseHeaderFields:["Set-Cookie":header],for:origin).first,
              cookie.domain==base.host,cookie.path=="/",cookie.name=="cs2s",
              cookie.value.hasPrefix("apple."),cookie.isHTTPOnly,cookie.isSecure,
              (cookie.expiresDate ?? .distantFuture)>Date() else{throw AccessIssue.delivery}
        return cookie
    }
}

@MainActor final class SubscriptionAccess:ObservableObject {
    static let monthly="com.propsgrader.ios.pro.monthly"
    static let yearly="com.propsgrader.ios.pro.yearly"
    private static let ids=[monthly,yearly]
    @Published var products:[Product]=[]
    @Published var selected=monthly
    @Published var busy=false
    @Published var message:String?
    @Published var loadingPlans=false
    @Published var purchased=false
    weak var owner:GraderSession?
    private(set) var operation=UUID()
    private var destination:URL?
    private var restoreRequested=false
    private var observing:Task<Void,Never>?
    private var lastRefresh:Date?
    private var refreshing=false
    private var pendingApproval=false
    init(owner:GraderSession){self.owner=owner}
    deinit { observing?.cancel() }

    func cancel() {
        operation=UUID();busy=false;pendingApproval=false;destination=nil;lastRefresh=nil
        restoreRequested=false;loadingPlans=false
    }
    static func prices() async throws -> [String:String] {
        let items=try await Product.products(for:ids)
        var result=[String:String]()
        for item in items where validPlan(item) {
            result[item.id==monthly ? "monthly":"yearly"]=item.displayPrice
        }
        guard result.count==2 else{throw AccessIssue.unavailable}
        return result
    }
    private static func validPlan(_ p:Product)->Bool {
        guard ids.contains(p.id),p.type == .autoRenewable,
              let period=p.subscription?.subscriptionPeriod else{return false}
        return period.value==1 && period.unit==(p.id==monthly ? .month:.year)
    }
    func prepare(destination:URL,restore:Bool,plan:String?=nil){
        cancel()
        self.destination=destination
        selected=plan=="yearly" ? Self.yearly:Self.monthly
        restoreRequested=restore
        message=nil;purchased=false;products=[]
    }
    func start() async {
        if restoreRequested {
            restoreRequested=false
            await restore()
            if owner?.showPlans != true{return}
        }
        await load()
    }
    func load() async {
        let op=operation
        loadingPlans=true
        defer{if op==operation {loadingPlans=false}}
        do {
            let rows=try await Product.products(for:Self.ids)
            guard operation==op else{return}
            products=Self.ids.compactMap{id in rows.first{p in
                p.id==id && Self.validPlan(p)
            }}
            guard products.contains(where:{$0.id==selected}) else{throw AccessIssue.unavailable}
            if message==AccessIssue.unavailable.errorDescription{message=nil}
        } catch {
            if op==operation && message==nil{message=AccessIssue.unavailable.errorDescription}
        }
    }
    private typealias Proof=VerificationResult<StoreKit.Transaction>
    private func latest() async -> Proof? {
        for await proof in StoreKit.Transaction.currentEntitlements {
            if case .verified(let t)=proof,Self.ids.contains(t.productID),
               !t.isUpgraded,t.revocationDate==nil {return proof}
        }
        return nil
    }
    private func grant(_ proof:Proof, target:URL?, op:UUID) async throws {
        guard case .verified(let t)=proof,Self.ids.contains(t.productID),
              t.revocationDate==nil,!t.isUpgraded else{throw AccessIssue.verification}
        guard operation==op,let owner else{throw AccessIssue.interrupted}
        let cookie=try await AppleMemberAPI.exchange(proof.jwsRepresentation,environment:AppleMemberAPI.environment(t.environment))
        try await owner.installApple(cookie,destination:target,operation:op)
        await t.finish()
        if operation==op{lastRefresh=Date();pendingApproval=false}
    }
    private func run(_ action:@escaping (UUID)async throws -> Void) async {
        guard !busy else{return}
        let op=operation
        busy=true;message=nil
        defer{if op==operation{busy=false}}
        do {
            if let prior=await owner?.memberCookie(),!prior.value.hasPrefix("apple.") {throw AccessIssue.conflict}
            guard op==operation else{return}
            try await action(op)
        } catch {
            if op==operation {
                message=(error as? AccessIssue)?.errorDescription ?? AccessIssue.delivery.errorDescription
            }
        }
    }
    func buy() async {
        guard let product=products.first(where:{$0.id==selected}) else{return}
        await run{[self] op in
            if let existing=await latest(){
                guard op==operation else{return}
                purchased=true
                try await grant(existing,target:destination,op:op)
                return
            }
            guard op==operation else{return}
            try await AppleMemberAPI.checkReady()
            guard op==operation else{return}
            let outcome:Product.PurchaseResult
            do {outcome=try await product.purchase()}
            catch StoreKitError.userCancelled {return}
            catch {throw AccessIssue.purchase((error as NSError).code)}
            switch outcome {
            case .success(let proof):
                guard op==operation else{return}
                purchased=true
                try await grant(proof,target:destination,op:op)
            case .pending:
                if op==operation{pendingApproval=true}
                throw AccessIssue.pending
            case .userCancelled:break
            @unknown default:throw AccessIssue.unavailable
            }
        }
    }
    func restore() async {
        await run{[self] op in
            // A plan this phone already knows opens at once. Only without one is Apple asked, which can bring up its sign-in.
            var found=await latest()
            if found==nil {
                do {try await AppStore.sync()}
                catch StoreKitError.userCancelled {return}
                catch {throw AccessIssue.verification}
                found=await latest()
            }
            guard let proof=found else{throw AccessIssue.missing}
            guard op==operation else{return}
            purchased=true
            try await grant(proof,target:destination,op:op)
        }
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
        observing=Task{[weak self] in
            for await change in StoreKit.Transaction.updates {
                guard let self,!Task.isCancelled else{return}
                guard case .verified(let t)=change,Self.ids.contains(t.productID) else{continue}
                if pendingApproval && !busy && t.revocationDate==nil && !t.isUpgraded {
                    await self.run{[self] op in
                        self.purchased=true
                        try await self.grant(change,target:self.destination,op:op)
                    }
                } else {await self.refresh(force:true)}
            }
        }
    }
    // Do not silently replace a signed-out or Whop session. The server rechecks access too.
    func refresh(force:Bool=false) async {
        guard !busy,!refreshing,let owner else{return}
        refreshing=true
        defer{refreshing=false}
        let op=operation
        guard let old=await owner.memberCookie(),old.value.hasPrefix("apple."),op==operation else{return}
        if !force,let lastRefresh,Date().timeIntervalSince(lastRefresh)<300{return}
        guard let proof=await latest() else{
            if force {await owner.expireApple(old,operation:op)}
            return
        }
        do {try await grant(proof,target:nil,op:op)}
        catch AccessIssue.verification {await owner.expireApple(old,operation:op)}
        catch { /* Preserve the existing server-checked cookie on transient errors. */ }
    }
}

struct SubscriptionSheet:View {
    @ObservedObject var access:SubscriptionAccess
    @Environment(\.dismiss) private var dismiss
    private var selected:Product? {access.products.first{$0.id==access.selected}}
    private func term(_ item:Product)->String {item.id==SubscriptionAccess.monthly ? "month":"year"}
    private func row(_ item:Product)->some View {
        let active=item.id==access.selected
        return Button {
            access.selected=item.id
        } label:{
            HStack(spacing:12) {
                Image(systemName:active ? "checkmark.circle.fill":"circle")
                    .foregroundStyle(active ? Ink.blue:Ink.muted)
                Text(item.displayName).font(.headline)
                Spacer(minLength:4)
                VStack(alignment:.trailing,spacing:2) {
                    Text(item.displayPrice).font(.title3.bold()).foregroundStyle(.white)
                    Text("per "+term(item)).font(.footnote).foregroundStyle(Ink.muted)
                }
            }
            .padding(16)
            .background(active ? Ink.blue.opacity(0.12):Ink.surface,in:RoundedRectangle(cornerRadius:18))
            .overlay(RoundedRectangle(cornerRadius:18).stroke(active ? Ink.blue:Color.white.opacity(0.13)))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? .isSelected:[])
        .disabled(access.busy)
    }
    var body:some View {
        NavigationStack {
            ScrollView {
                VStack(alignment:.leading,spacing:18) {
                    Image(systemName:"chart.line.uptrend.xyaxis").font(.largeTitle.bold())
                        .foregroundStyle(Ink.blue).accessibilityHidden(true)
                    Text("Your full research board").font(.largeTitle.weight(.heavy)).tracking(-0.9)
                    VStack(alignment:.leading,spacing:12){
                        Label("Compare lines across apps",systemImage:"arrow.left.arrow.right")
                        Label("Explore grades, history and matchups",systemImage:"chart.bar.fill")
                        Label("Build slips and track results",systemImage:"list.bullet.rectangle")
                    }.font(.subheadline.weight(.medium)).foregroundStyle(.white).tint(Ink.blue)
                    if access.loadingPlans || access.busy {
                        ProgressView(access.loadingPlans ? "Loading plans":"Checking with Apple")
                            .frame(maxWidth:.infinity).tint(Ink.blue)
                    }
                    if let message=access.message {
                        Text(message).font(.callout).foregroundStyle(Ink.orange)
                            .accessibilityLabel("Purchase status. "+message)
                    }
                    if !access.purchased {
                        ForEach(access.products,id:\.id){item in row(item)}
                        if let item=selected {
                            Button {
                                Task{await access.buy()}
                            } label:{
                                Text("Subscribe for "+item.displayPrice+" / "+term(item))
                                    .font(.headline).foregroundStyle(Ink.base)
                                    .frame(maxWidth:.infinity,minHeight:54)
                                    .background(Ink.blue,in:RoundedRectangle(cornerRadius:17))
                            }.buttonStyle(.plain).disabled(access.busy)
                            Text("Apple charges your Apple Account when you confirm. Your subscription renews automatically at "+item.displayPrice+" per "+term(item)+" unless canceled at least 24 hours before the period ends. Manage or cancel in Apple Account settings.")
                                .font(.footnote).foregroundStyle(Ink.muted)
                        } else if !access.loadingPlans && !access.busy {
                            Button("Reload plans"){Task{await access.load()}}.buttonStyle(.bordered)
                        }
                    }
                    Text("Apple includes Prop Grader only. The Whop membership also includes 1Time Esports plays.")
                        .font(.footnote).foregroundStyle(.white)
                    Text("No Whop account required. Already a Whop member? Close this screen and sign in to avoid paying twice.")
                        .font(.footnote).foregroundStyle(Ink.muted)
                    VStack(spacing:0){
                        Button("Restore Purchases"){Task{await access.restore()}}
                            .frame(minHeight:44).disabled(access.busy || access.loadingPlans)
                        Button("Manage Apple subscription"){access.manage()}
                            .frame(minHeight:44).disabled(access.busy)
                        HStack(spacing:26){
                            Link("Privacy",destination:Site.publicRoot.appendingPathComponent("privacy"))
                            Link("Terms of Use",destination:URL(string:"https://www.apple.com/legal/internet-services/itunes/dev/stdeula/")!)
                        }.font(.footnote).frame(minHeight:44)
                    }.frame(maxWidth:.infinity)
                }.padding(.horizontal,22).padding(.vertical,16)
            }
            .background(LinearGradient(colors:[Ink.blue.opacity(0.12),Ink.base],startPoint:.topLeading,endPoint:.center).background(Ink.base))
            .navigationTitle("Prop Grader Pro").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement:.cancellationAction){
                    Button("Close"){dismiss()}.disabled(access.busy)
                }
            }
        }
        .tint(Ink.blue)
        .interactiveDismissDisabled(access.busy)
        .task {await access.start()}
    }
}
