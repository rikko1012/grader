import Foundation
import SwiftUI
import WebKit
import AuthenticationServices
import UniformTypeIdentifiers

@MainActor final class WeakBridge:NSObject,WKScriptMessageHandler {
    weak var owner:GraderSession?
    init(_ owner:GraderSession) {self.owner=owner}
    func userContentController(_ userContentController:WKUserContentController,didReceive message:WKScriptMessage) {
        guard let owner, message.webView === owner.web,
              message.frameInfo.isMainFrame, let source=message.frameInfo.address,
              (Site.firstParty(source) || Site.testOrigin(source)),source.host==owner.web.url?.host,
              let body=message.body as? [String:Any] else{return}
        if message.name=="pgPurchase" {
            guard Site.firstParty(source),Site.firstParty(owner.web.url),
                  let action=body["action"] as? String else{return}
            if action=="prices" {
                owner.quotePlans(for:source)
                return
            }
            var ticket=owner.ticket
            if let key=body["attempt"] as? String,!key.isEmpty,key.utf8.count<=64 {ticket.attempt=key}
            owner.appleAction(action, intent:body["next"] as? String, plan:body["plan"] as? String, page:ticket)
            return
        }
        if message.name==NoticePage.name {
            // Only our own member page. The public site, a sign-in page and a frame inside a page get no answer.
            guard Site.https(source),Site.memberHost(source.host),let shown=owner.web.url,Site.https(shown),Site.memberHost(shown.host),
                  !shown.path.hasPrefix("/auth/"),let action=body["action"] as? String else{return}
            owner.notices(action,page:owner.ticket)
            return
        }
        guard message.name==PhoneBridge.name else{return}
        if body["action"] as? String=="haptic" {
            guard Site.firstParty(source),Site.firstParty(owner.web.url),
                  source.path==owner.web.url?.path,!source.path.hasPrefix("/auth/"),
                  let word=body["kind"] as? String,let kind=PhoneFeedback(rawValue:word) else{return}
            owner.respond(kind)
            return
        }
        if body["action"] as? String=="pullOwner" {
            guard source.path==owner.web.url?.path,let inside=body["inside"] as? Bool else{return}
            owner.boardPull(inside)
            return
        }
        if body["action"] as? String=="gesture"{owner.noteGesture();return}
        if body["action"] as? String=="settings"{owner.options=true;return}
        guard body["action"] as? String=="lab" else{return}
        if let input=body["study"] {
            guard let safe=Study.decode(input) else{return}
            owner.study=safe
        } else {owner.study = .empty}
    }
}

/// One page as it stands in the browser now. Every page that opens after it has another number, also at the same address.
struct PageTicket {
    weak var web:WKWebView?
    let page:UUID
    var attempt:String?=nil  // UI correlation only, no account or receipt data
}

@MainActor final class GraderSession:NSObject,ObservableObject,WKNavigationDelegate,WKUIDelegate {
    private var quoteTask:Task<Void,Never>?
    @Published var showPlans=false
    lazy var subscriptions=SubscriptionAccess(owner:self)
    @Published var options=false
    @Published var study:Study?
    @Published var loading=true {didSet{if !loading{welcome=false}}}
    @Published var welcome=false             // the wait for the board right after a purchase
    private var page=UUID()
    var ticket:PageTicket {PageTicket(web:web,page:page)}
    @Published var signingIn=false
    @Published var issue:String?
    @Published var dialog:SiteDialog?
    @Published var share:URL?
    @Published var auxPage=false
    private var lastSiteURL:URL?
    private var rootRead:URL?
    private var rootMethod:String?
    private var rootRetries=0
    @Published private(set) var reconnecting=false
    private var rootRecovery:Task<Void,Never>?
    private var loaded=false
    private var inFlightLogin=false
    private var attempt:UUID?
    private var systemSheet:ASWebAuthenticationSession?
    private weak var anchor:UIWindow?
    private var authTask:Task<Void,Never>?
    private var inbound:URL?
    private var ready=false
    private var edgeTask:Task<Void,Never>?
    private var generation=UUID()
    private var retryLine:URL?
    private var callbackNavigation:WKNavigation?
    private var callbackIssued=false
    private var callbackTries=0
    private static let otherAccountKey="pg.signin.other-account"
    /// Set by a sign-out: the next sign-in must offer an empty Whop page, so somebody else can sign in on this phone.
    private var otherAccount:Bool {
        get{UserDefaults.standard.bool(forKey:Self.otherAccountKey)}
        set{UserDefaults.standard.set(newValue,forKey:Self.otherAccountKey)}
    }
    var signingOut=false
    /// This person signed out in this run of the app: until the next launch no plan opens the board without a tap. Never saved.
    var signedOut=false
    private var logoutNeeded=false
    private var logoutRoot=Site.memberRoot
    private var clearing=false
    private var lastGesture:Date?
    func noteGesture(){lastGesture=Date()}
    /// A real tap of the last two seconds, for one thing only.
    func takeGesture()->Bool {
        defer{lastGesture=nil}
        return lastGesture.map{Date().timeIntervalSince($0)<2} ?? false
    }
    private var pending:String?
    private var recovery:Date?
    var activeDownload:WKDownload?
    var downloadPath:URL?
    private let control=UIRefreshControl()
    private var feedback=FeedbackGate()
    private var showing:Task<Void,Never>?
    private var refreshing:UUID?
    private var held=false                   // a plan Apple names is being opened: the signed-out page stays behind the opening cover
    private var drawn=false                  // that page is ready to be seen
    func respond(_ kind:PhoneFeedback) {
        guard !UserDefaults.standard.bool(forKey:PhoneFeedback.mutedKey),
              web.window?.windowScene?.activationState == .foregroundActive,
              !loading,issue==nil,!signingOut,!signingIn,!showPlans,study==nil,dialog==nil,
              feedback.allow(kind,at:Date().timeIntervalSinceReferenceDate) else{return}
        // UIKit respects the device haptics setting. Use view-bound generators
        // where available, and retain the same interaction on iOS 17.4.
        switch kind {
        case .select:
            if #available(iOS 17.5,*) {UISelectionFeedbackGenerator(view:web).selectionChanged()}
            else {UISelectionFeedbackGenerator().selectionChanged()}
        case .light,.medium:
            let style:UIImpactFeedbackGenerator.FeedbackStyle=kind == .medium ? .medium:.light
            if #available(iOS 17.5,*) {UIImpactFeedbackGenerator(style:style,view:web).impactOccurred()}
            else {UIImpactFeedbackGenerator(style:style).impactOccurred()}
        case .success,.error:
            let result:UINotificationFeedbackGenerator.FeedbackType=kind == .success ? .success:.error
            if #available(iOS 17.5,*) {UINotificationFeedbackGenerator(view:web).notificationOccurred(result)}
            else {UINotificationFeedbackGenerator().notificationOccurred(result)}
        }
    }
    // The member board has its own inner scroller with an in-place refresh.
    // Never let an outer rubber band trigger a second load of the same data.
    func boardPull(_ inside:Bool) {
        let scroll=web.scrollView
        if inside {
            if scroll.refreshControl != nil {control.endRefreshing();scroll.refreshControl=nil}
        } else if scroll.refreshControl==nil {scroll.refreshControl=control}
        scroll.alwaysBounceVertical = !inside
    }
    private func prepareScroll(_ w:WKWebView) {
        w.scrollView.contentInsetAdjustmentBehavior = .never
        w.scrollView.keyboardDismissMode = .interactive
        w.scrollView.alwaysBounceVertical=true
        w.scrollView.refreshControl=control
    }
    private let dataStore=WKWebsiteDataStore.default()
    lazy var web:WKWebView = {
        let config=WKWebViewConfiguration()
        config.websiteDataStore=dataStore
        config.allowsInlineMediaPlayback=true
        config.applicationNameForUserAgent="PropGraderApp/1.0"
        config.userContentController.add(WeakBridge(self),name:PhoneBridge.name)
        config.userContentController.add(WeakBridge(self),name:"pgPurchase")
        config.userContentController.add(WeakBridge(self),name:NoticePage.name)
        PhoneBridge.start(on:config.userContentController)
        let w=WKWebView(frame:.zero,configuration:config)
        w.allowsBackForwardNavigationGestures=true
        w.navigationDelegate=self
        w.uiDelegate=self
        w.isOpaque=false
        w.backgroundColor = .clear
        w.underPageBackgroundColor = UIColor(red:0.04,green:0.05,blue:0.065,alpha:1)
        control.addTarget(self,action:#selector(refresh),for:.valueChanged)
        control.tintColor=UIColor(Ink.blue)
        control.accessibilityLabel="Refresh Prop Grader"
        prepareScroll(w)
        return w
    }()
    func start(_ route:String?=nil)async {
        if loaded {if let route {await quickAction(route)};return}
        loaded=true
        let browser=web
        let rules=#"[{"trigger":{"url-filter":"^https?://t\\.whop\\.tw/"},"action":{"type":"block"}}]"#
        if let rule=try? await WKContentRuleListStore.default().compileContentRuleList(forIdentifier:"PropGraderNoPixel",encodedContentRuleList:rules) {
            browser.configuration.userContentController.add(rule)
        }
#if DEBUG && targetEnvironment(simulator)
        let flags=ProcessInfo.processInfo.arguments
        let launchRoute=flags.contains("--open-lab") ? "lab":(route ?? "home")
        if flags.contains("--open-plans") {
            ready=true
            appleAction("subscribe")
            return
        }
        if flags.contains("--direct-probe") {
            ready=true
            await probeDirect()
            return
        }
        if flags.contains("--notice-probe") {
            ready=true
            await probeNotices()
            return
        }
        if flags.contains("--fixture") {
            let action=flags.first(where:{$0.hasPrefix("--screen=")})?.dropFirst(9) ?? "board"
            guard ["board","card","slips","more","options","edge","picks","lines","lab","tools","cs2","sport","potd","maps","compact","nfl","history","evidence","match","search"].contains(String(action)) else{return}
            load(URL(string:"http://127.0.0.1:8764/?screen=\(action)#/board?sport=\(action=="cs2" || action=="maps" ? "cs2":(action=="nfl" ? "nfl":"nba"))")!)
            return
        }
#else
        let launchRoute=route ?? "home"
#endif
        ready=true
        subscriptions.observe()
        if let line=inbound{
            inbound=nil
            openPage(line)
            await refreshApple()
            _=await subscriptions.collectBeforeLogin(line)
            return
        }
        await quickAction(launchRoute)
        await refreshApple()
        // A plan Apple sold while the app was closed, also if its own notice does not come, or the plan of a phone that lost its session.
        await subscriptions.collect(quiet:true,opened:true)
    }
    private func hasMemberSession()async ->Bool {
        // Only check existence. WebKit owns the secure cookie and performs every authenticated request.
        return await memberCookie() != nil
    }
    func quickAction(_ route:String)async {
        guard !inFlightLogin,!signingOut,!logoutNeeded else{return}
        let requestID=UUID()
        generation=requestID
        retryLine=nil
        if route=="lab"{study = .empty;if web.url != nil{return}}
        if route != "lab"{study=nil}
        edgeTask?.cancel()
        pending=route=="edge" ? route:nil
        let member=await memberCookie()
        guard generation==requestID,!inFlightLogin,!signingOut else{return}
        if let member {
            if route=="edge",Site.firstParty(web.url),Site.memberHost(web.url?.host),
               web.url?.path=="/",web.url?.query==nil,!web.isLoading{
                followEdge()
                return
            }
            load(Site.board(route=="edge" ? "board":route));return
        }
        if Site.shortcuts[route] != nil {
            // An approval from a previous launch may have no new StoreKit notice.
            // Give it, or the plan of a phone that lost its session, the requested
            // route before presenting a Whop login. The page does not wait for that.
            if web.url==nil{load(Site.publicRoot)}
            if await subscriptions.collectBeforeLogin(Site.board(route=="edge" ? "board":route)){return}
            guard generation==requestID,!inFlightLogin,!signingOut,!logoutNeeded else{return}
            beginLogin(Site.login(for:route=="edge" ? "board":route))
        }else{load(Site.publicRoot)}
    }
    private func stopRootRead() {
        rootRecovery?.cancel()
        rootRecovery=nil
        rootRead=nil
        rootMethod=nil
        rootRetries=0
        if reconnecting{reconnecting=false}
    }
    private func recoverPage(_ response:HTTPURLResponse) -> Bool {
        guard let target=rootRead,canUseApple,!subscriptions.engaged,!showPlans,
              let delay=Site.readDelay(target,response:response.url,method:rootMethod,
                                      status:response.statusCode,attempt:rootRetries,
                                      retryAfter:response.value(forHTTPHeaderField:"Retry-After")) else{return false}
        let run=generation,original=page,browser=web
        rootRetries+=1
        if rootRetries==2{reconnecting=true}
        rootMethod=nil
        let pause=UInt64((delay+Double.random(in:0.05...0.4))*1_000_000_000)
        rootRecovery?.cancel()
        rootRecovery=Task { [weak self,weak browser] in
            do{try await Task.sleep(nanoseconds:pause)}catch{return}
            guard let self,let browser,browser===self.web,self.rootRead==target,
                  self.page==original,self.generation==run,self.canUseApple,!Task.isCancelled else{return}
            self.rootRecovery=nil
            guard !self.subscriptions.engaged,!self.showPlans else{self.stopRootRead();return}
            // Preserve the requested route without resetting its retry budget.
            if browser.load(URLRequest(url:target,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:35))==nil {
                self.failure("Could not refresh the page. Try again.")
            }
        }
        return true
    }
    private func load(_ target:URL) {
        guard Site.firstParty(target)||Site.testOrigin(target) else{return}
        stopRootRead()
        if Site.recoverableRoot(target) && canUseApple {rootRead=target}
        issue=nil
        if target.path=="/auth/login" {beginLogin(target);return}
        if web.url==nil {loading=true}
        web.load(URLRequest(url:target,cachePolicy:.reloadRevalidatingCacheData,timeoutInterval:35))
    }
    func openShared(_ url:URL) {
        guard let line=Site.sharedLine(url) else{return}
        openPage(line)
    }
    /// A page of ours that has been checked: a shared line, or the page a notification names.
    func openPage(_ line:URL) {
        generation=UUID()
        guard ready,!signingOut,!logoutNeeded,!inFlightLogin else{inbound=line;return}
        inbound=nil
        // Another place on the board that is on the screen already: nothing is loaded that a later "Try again" would have to repeat.
        let here=Site.memberHost(web.url?.host) && web.url?.path=="/" && web.url?.query==nil && !web.isLoading && issue==nil
        retryLine=here && line.path=="/" && line.query==nil ? nil:line
        edgeTask?.cancel();pending=nil;study=nil;options=false
        load(line)
    }
    private func followEdge(){
        edgeTask?.cancel()
        let w=web
        edgeTask=Task{[weak self,weak w] in
            for _ in 0..<35 {
                guard let self, let w, w===self.web,self.pending=="edge",!Task.isCancelled,
                      !self.inFlightLogin,Site.memberHost(w.url?.host) else{return}
                let saved=try? await w.evaluateJavaScript("""
                  (()=>{const bar=document.querySelector('.sc-v3-tabs'),hub=document.getElementById('u-hub');
                    if(!hub||hub.hidden||!bar)return false;
                    const e=bar.querySelector('[data-v3-nav="edge"]');
                    if(e&&!e.hidden&&e.getClientRects().length){e.click();return true}
                    return false})()
                  """) as? Bool
                if saved==true{self.pending=nil;return}
                try? await Task.sleep(nanoseconds:160_000_000)
            }
            // The site substitutes Public Record for Edge when its price tools are unavailable.
            guard let self,let w,w===self.web,!Task.isCancelled,self.pending=="edge",!self.inFlightLogin,
                  Site.memberHost(w.url?.host) else{return}
            self.pending=nil
            _=try? await w.evaluateJavaScript("""
               (()=>{let b=document.querySelector('.sc-v3-tabs [data-v3-nav="record"]:not([hidden])');
                 if(b&&b.getClientRects().length)b.click();})()
               """)
        }
    }
    @objc func refresh() {
        guard refreshing==nil else{return}
        guard !signingIn,!signingOut,!inFlightLogin,!showPlans else{control.endRefreshing();return}
        if logoutNeeded || issue != nil {control.endRefreshing();retry();return}
        guard let url=web.url,Site.firstParty(url) || Site.testOrigin(url),!url.path.hasPrefix("/auth/") else{
            control.endRefreshing();load(lastSiteURL ?? Site.publicRoot);return
        }
        let browser=web,id=UUID(),document=page
        refreshing=id
        browser.callAsyncJavaScript(PhoneBridge.refresh,arguments:[:],in:nil,in:.defaultClient) { [weak self,weak browser] result in
            guard let self,let browser,self.web===browser,self.refreshing==id else{return}
            self.refreshing=nil;self.control.endRefreshing()
            guard self.page==document,browser.url==url,!browser.isLoading,
                  !self.signingIn,!self.signingOut,!self.showPlans else{return}
            // A failed script is never a reason to discard a card, draft or selection.
            if case let .success(answer)=result,answer as? Bool == false {browser.reload()}
        }
    }
    private func cancelPresentation(){
        showing?.cancel();showing=nil
        refreshing=nil;control.endRefreshing()
    }
    private func reveal(_ browser:WKWebView) {
        guard loading,!signingOut,!inFlightLogin,Site.firstParty(browser.url) || Site.testOrigin(browser.url) else{return}
        let document=page
        // No minimum delay. The short fallback also works for suspended frames.
        showing=Task { [weak self,weak browser] in
            do {try await Task.sleep(for:.milliseconds(1500))}catch{return}
            guard let self,let browser,browser===self.web,document==self.page,
                  !self.signingOut,!self.inFlightLogin,!Task.isCancelled else{return}
            self.showing=nil;self.uncover()
        }
        browser.callAsyncJavaScript(PhoneBridge.firstPaint,arguments:[:],in:nil,in:.defaultClient){[weak self,weak browser] result in
            guard let self,let browser,browser===self.web,self.page==document,self.showing != nil,
                  !self.signingOut,!self.inFlightLogin,case .success=result else{return}
            self.showing?.cancel();self.showing=nil;self.uncover()
        }
    }
    private func uncover() {
        if held {drawn=true}else{loading=false}
    }
    /// Keeps the opening cover while a plan is on its way to its board, so nobody who pays sees the sales page first. It never brings the cover
    /// back over a page that is shown already, and it lets go after eight seconds at the latest.
    static var cover:TimeInterval=8
    func hold(_ on:Bool) {
        if on {
            guard loading,!held else{return}
            held=true;drawn=false
            Task{[weak self] in
                try? await Task.sleep(for:.seconds(Self.cover))
                self?.hold(false)
            }
        } else if held {
            held=false
            if drawn{loading=false}
        }
    }

    func reset()async {
        guard !clearing else{return}
        cancelApple()
        clearing=true;logoutNeeded=false;signingOut=true;otherAccount=true
        discardExport();abandonAuth();generation=UUID();inbound=nil;retryLine=nil;edgeTask?.cancel()
        web.stopLoading()
        issue=nil;lastSiteURL=nil;signingIn=false;inFlightLogin=false;pending=nil;lastGesture=nil
        study=nil;auxPage=false;dismissSiteDialog()
        loading=true;web.isHidden=true
        // A new WKWebView drops in-memory back-forward snapshots of the prior account.
        let old=web
        old.navigationDelegate=nil;old.uiDelegate=nil
        await Self.forget(await dataStore.httpCookieStore.allCookies())
        await dataStore.removeData(ofTypes:WKWebsiteDataStore.allWebsiteDataTypes(),modifiedSince:.distantPast)
        replaceBrowser()
        clearing=false;signingOut=false
        if let line=inbound{openPage(line)}else{load(Site.publicRoot)}
    }
    @Published var revision=0
    private func replaceBrowser() {
        stopRootRead()
        dismissSiteDialog()
        discardExport()
        held=false
        let config=web.configuration
        let w=WKWebView(frame:.zero,configuration:config)
        w.navigationDelegate=self;w.uiDelegate=self;w.allowsBackForwardNavigationGestures=true
        w.isOpaque=false;w.backgroundColor = .clear;w.underPageBackgroundColor=web.underPageBackgroundColor
        cancelPresentation()
        prepareScroll(w)
        web=w;revision+=1
    }
    private func dismissSiteDialog() {
        let pendingDialog=dialog
        dialog=nil
        pendingDialog?.cancel()
    }
    func goBack() {
        if signingIn {cancelLogin();return}
        if web.canGoBack {web.goBack()}else{Task{await quickAction("home")}}
    }
    private func abandonAuth() {
        if inFlightLogin{Task{[weak self] in await self?.subscriptions.collect()}}
        attempt=nil;authTask?.cancel();authTask=nil
        callbackIssued=false;callbackNavigation=nil
        let old=systemSheet;systemSheet=nil
        inFlightLogin=false;signingIn=false
        old?.cancel();anchor=nil
    }
    func cancelLogin() {
        let needsReset=inFlightLogin && attempt==nil
        abandonAuth();pending=nil
        if needsReset {web.stopLoading();web.navigationDelegate=nil;web.uiDelegate=nil;replaceBrowser()}
        if let line=inbound {openPage(line);return}
        if needsReset || web.url==nil {load(retryLine ?? lastSiteURL ?? Site.publicRoot)}
    }
    private func loginFailed(_ id:UUID, cancelled:Bool=false) {
        guard attempt==id else{return}
        if web.url != nil{loading=false}
        cancelLogin()
        if !cancelled,dialog==nil,!signingOut {
            dialog=SiteDialog(message:"Sign-in didn’t finish. Check your connection and try signing in again.",accept:{},decline:nil)
        }
    }
    private func beginLogin(_ request:URL){
        guard !inFlightLogin,!signingOut,Site.firstParty(request),request.path=="/auth/login" else{return}
        stopRootRead()
        // Only opened: nobody has signed in yet, so a purchase still on its way stays this person's. collect() decides when the sign-in closes.
        showPlans=false;subscriptions.stop()
        let start=Site.signInTarget(request,for:web.url), id=UUID()
        generation=UUID()
        issue=nil;attempt=id;signingIn=true;inFlightLogin=true;lastGesture=nil
        if let original=web.url.flatMap(Site.sharedLine) {retryLine=original}
        authTask=Task{[weak self] in
            // The site answers 502 for up to a minute while a new version starts: ask again before giving up.
            for tries in 0..<8 {
                do {
                    let login=try await MemberLogin.challenge(at:start)
                    guard !Task.isCancelled,let self else{return}
                    // Signed in already (no membership on that account) or just signed out: an empty Whop page. Otherwise the phone's own
                    // Whop sign-in is used, so a buyer who is signed in at Whop in Safari does not type an email and a code again.
                    let signedIn=await self.memberCookie() != nil
                    self.presentLogin(login,id:id,empty:signedIn || self.otherAccount)
                    return
                } catch {
                    guard !Task.isCancelled else{return}
                    guard tries<7,(error as? URLError)?.code == .badServerResponse else{self?.loginFailed(id);return}
                    try? await Task.sleep(nanoseconds:3_000_000_000)
                    guard !Task.isCancelled else{return}
                }
            }
        }
    }
    private func presentLogin(_ login:MemberLogin,id:UUID,empty:Bool){
        guard id==attempt else{return}
        guard web.window != nil,login.active else{loginFailed(id);return}
        let session=ASWebAuthenticationSession(url:login.authorize,
                callback:.https(host:Site.callbackHost,path:Site.callbackPath)) { [weak self] url,error in
            Task { @MainActor [weak self] in
                guard let self,self.attempt==id,self.systemSheet != nil else{return}
                self.systemSheet=nil;self.anchor=nil
                guard error==nil,let url,let callback=login.returnURL(url) else{
                    self.loginFailed(id,cancelled:(error as? ASWebAuthenticationSessionError)?.code == .canceledLogin)
                    return
                }
                self.loading=true            // one quiet screen from the closing sheet to the board, never the signed-out page in between
                await self.completeLogin(callback,login:login,id:id)
            }
        }
        anchor=web.window
        session.presentationContextProvider=self
        // A member who signs out must be able to choose a different Whop account.
        session.prefersEphemeralWebBrowserSession=empty
        systemSheet=session
        if !session.start(){loginFailed(id)}
    }
    private func completeLogin(_ url:URL,login:MemberLogin,id:UUID)async {
        let store=dataStore.httpCookieStore
        guard attempt==id,login.active else{loginFailed(id);return}
        for cookie in login.cookies {
            guard attempt==id else{return}
            await store.setCookie(cookie)
        }
        let saved=await store.allCookies()
        guard attempt==id,login.active,login.cookies.allSatisfy({c in
            saved.contains{$0.name==c.name && $0.domain==c.domain && $0.path==c.path && $0.value==c.value && $0.isSecure && $0.isHTTPOnly}
        }) else{loginFailed(id);return}
        // Only the original callback on the member host exchanges the code and decides access.
        // The system browser, provider and sign-in page are never part of the board's back stack.
        attempt=nil;authTask=nil
        web.stopLoading();web.navigationDelegate=nil;web.uiDelegate=nil
        replaceBrowser()
        auxPage=false;loading=true
        callbackTries=0
        openCallback(url)
        if callbackNavigation==nil {failure("Sign-in could not be completed. Please sign in again.")}
    }

    private func openCallback(_ url:URL){
        callbackIssued=true
        callbackNavigation=web.load(URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:65))
    }
    /// The site is starting anew and has not seen the callback yet, so its one-time code is still good: ask again.
    private func callbackAgain(_ url:URL){
        callbackTries+=1
        let run=generation
        Task{[weak self] in
            try? await Task.sleep(nanoseconds:3_000_000_000)
            guard let self,self.generation==run,self.inFlightLogin,self.attempt==nil else{return}
            self.openCallback(url)
        }
    }

    func retry(){
        guard !signingOut,!clearing else{return}
        if logoutNeeded{
            signingOut=true
            issue=nil;loading=true
            load(logoutRoot.appendingPathComponent("auth/logout"))
            return
        }
        if inFlightLogin{abandonAuth()}
        issue=nil;loading=true
        if let line=inbound ?? retryLine {openPage(line);return}
        if let target=lastSiteURL {load(target)}else{Task{await quickAction("home")}}
    }
    func webView(_ w:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
        guard w===web,let u=action.request.url else{decisionHandler(.cancel);return}
        if action.targetFrame?.isMainFrame==false {
            decisionHandler(["https","about","blob","data"].contains(u.scheme ?? "") || Site.testOrigin(u) ? .allow:.cancel)
            return
        }
        let newWindow=action.targetFrame==nil
        let userTap=action.navigationType == .linkActivated
        if let target=rootRead {
            if !newWindow,action.navigationType == .other,!action.shouldPerformDownload,
               action.request.httpMethod=="GET",Site.recoverableRoot(u),target.host==u.host,
               (target.fragment==u.fragment || u.fragment==nil) {
                rootMethod=action.request.httpMethod
            } else {
                stopRootRead()
            }
        }
        // Without a source frame (iOS before 18.6) only a tap or a new window counts as our page's own, and only while our page is shown.
        let source:URL?
        if let frame=action.source{source=frame.address}else{source=userTap || newWindow ? w.url:nil}
        let fromSite=Site.firstParty(source) || Site.testOrigin(source)
        if action.shouldPerformDownload && fromSite && (Site.firstParty(u) || u.scheme=="blob"){
            decisionHandler(.download);return
        }
        if Site.firstParty(u) || Site.testOrigin(u) {
            if u.path=="/auth/login" {
                decisionHandler(.cancel)
                if fromSite && !inFlightLogin{beginLogin(u)}
                return
            }
            if u.path==Site.callbackPath {
                guard callbackIssued, inFlightLogin,attempt==nil,u.host==Site.callbackHost,
                      !newWindow,action.navigationType != .backForward else{decisionHandler(.cancel);return}
                callbackIssued=false
            }
            // The server expires its own cookie. An ordinary sign-out must preserve preferences
            // and drafts. Replace just the navigation history after the server confirms sign-out.
            if u.path=="/auth/logout" {
                cancelApple()
                abandonAuth();generation=UUID();retryLine=nil;lastSiteURL=nil;pending=nil;lastGesture=nil
                signingOut=true;logoutNeeded=true;loading=true
                edgeTask?.cancel();dismissSiteDialog();discardExport();study=nil
                logoutRoot=Site.memberRoot
                if u.host != logoutRoot.host {
                    decisionHandler(.cancel)
                    load(logoutRoot.appendingPathComponent("auth/logout"))
                    return
                }
            }

            if newWindow {decisionHandler(.cancel);w.load(action.request);return}
            decisionHandler(.allow);return
        }
        if u.scheme=="blob" && fromSite {decisionHandler(.download);return}
        // Only user-opened external links leave the app. Never forward a WebKit cookie or authorization header.
        decisionHandler(.cancel)
        let intentional=userTap || lastGesture.map{Date().timeIntervalSince($0)<2}==true
        if !signingOut && !inFlightLogin && fromSite && intentional &&
            (Site.https(u) || ["mailto","tel","prizepicks","underdog","discord"].contains(u.scheme?.lowercased() ?? "")) {
            lastGesture=nil
            UIApplication.shared.open(u,options:[:]){[weak self] ok in
                guard !ok,let self,self.web===w,!self.signingOut,self.dialog==nil else{return}
                self.dialog=SiteDialog(message:"This destination could not be opened on this iPhone.",accept:{},decline:nil)
            }
        }
    }
    func webView(_ w:WKWebView,decidePolicyFor response:WKNavigationResponse,decisionHandler:@escaping (WKNavigationResponsePolicy)->Void){
        guard w===web else{decisionHandler(.cancel);return}
        if response.isForMainFrame,let r=response.response as? HTTPURLResponse,[502,503,504].contains(r.statusCode),
           let url=r.url,Site.firstParty(url),url.path==Site.callbackPath,inFlightLogin,attempt==nil,callbackTries<20 {
            decisionHandler(.cancel);callbackAgain(url);return
        }
        if response.isForMainFrame,let url=response.response.url,Site.firstParty(url),
           url.path.hasPrefix("/auth/"),signingOut || (inFlightLogin && attempt==nil){
            decisionHandler(.cancel);failure("Sign-in or sign-out did not finish. Reconnect and try again.");return
        }
        if response.isForMainFrame,let r=response.response as? HTTPURLResponse,r.statusCode>=400,
            signingOut || (inFlightLogin && attempt==nil){
            decisionHandler(.cancel);failure("The account request was interrupted. Please try again.");return
        }
        if response.isForMainFrame,let r=response.response as? HTTPURLResponse,recoverPage(r){
            decisionHandler(.cancel);return
        }
        if !response.canShowMIMEType, response.isForMainFrame {
            decisionHandler(Site.firstParty(response.response.url) ? .download:.cancel);return
        }
        if response.isForMainFrame,let r=response.response as? HTTPURLResponse, r.statusCode>=500 {
            decisionHandler(.cancel);failure("The service is temporarily unavailable. Your account has not been changed.");return
        }
        decisionHandler(.allow)
    }

    func webView(_ w:WKWebView,didCommit navigation:WKNavigation!){
        guard w===web else{return}
        stopRootRead()
        cancelPresentation()
        page=UUID();drawn=false
        if logoutNeeded && !signingOut{return}
        boardPull(false)
        issue=nil
        if let u=w.url, Site.firstParty(u), !u.path.hasPrefix("/auth/"){
            if signingOut {
                loading=true
                Task { [weak self,weak w] in
                    guard let self, let w, self.web===w else{return}
                    let remains=await self.hasMemberSession()
                    guard self.web===w else{return}
                    self.signingOut=false
                    if remains {self.failure("Sign-out did not finish. Reconnect and try again.");return}
                    self.otherAccount=true
                    w.stopLoading();w.navigationDelegate=nil;w.uiDelegate=nil
                    self.logoutNeeded=false;self.lastSiteURL=nil;self.replaceBrowser()
                    if let line=self.inbound {self.openPage(line)}else{self.load(Site.publicRoot)}
                }
                return
            }
            if attempt==nil && inFlightLogin && u.host==Site.callbackHost {
                abandonAuth()
                Task{[weak self] in if let self,await self.hasMemberSession(){self.otherAccount=false;self.signedOut=false}}
            }
            auxPage=Site.showsBack(u)
            if u.path=="/" && u.query==nil {lastSiteURL=u}
        }
        reveal(w)
    }
    func webView(_ w:WKWebView,didFinish navigation:WKNavigation!) {
        guard w===web else{return}
        if signingOut || logoutNeeded{return}
        // A cached page may finish before WebKit has drawn its first frame.
        if showing==nil || inFlightLogin {cancelPresentation();uncover()}
        issue=nil
        if !inFlightLogin,let line=inbound {openPage(line);return}
        if let u=w.url,Site.firstParty(u),!u.path.hasPrefix("/auth/"){retryLine=nil}
        if Site.memberHost(w.url?.host),!inFlightLogin,pending=="edge",w.url?.path=="/"{followEdge()}
        if Site.firstParty(w.url),w.url?.path=="/",w.url?.query==nil{lastSiteURL=w.url}
    }
    private func failure(_ message:String) {
        cancelPresentation()
        stopRootRead()
        if attempt != nil || clearing{return}
        abandonAuth();pending=nil;loading=false;issue=logoutNeeded ? "Sign-out did not finish. Try again or clear this phone’s website data in iPhone options.":message
        control.endRefreshing();signingOut=false
    }
    private func navigationError(_ error:Error){
        let e=error as NSError
        if (e.domain==NSURLErrorDomain && e.code==NSURLErrorCancelled) ||
            (e.domain=="WebKitErrorDomain" && e.code==102) {return}
        failure("Check your connection and try again. Current lines need a live connection.")
    }
    func webView(_ w:WKWebView,didFail navigation:WKNavigation!,withError error:Error){if w===web{navigationError(error)}}
    func webView(_ w:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error){if w===web{navigationError(error)}}
    func webViewWebContentProcessDidTerminate(_ w:WKWebView){
        guard w===web,!clearing else{return}
        dismissSiteDialog()
        if signingOut{failure("Sign-out did not finish.");return}
        if inFlightLogin {
            abandonAuth();signingOut=false;loading=false
            w.navigationDelegate=nil;w.uiDelegate=nil;replaceBrowser()
            retry();return
        }
        if let recovery, Date().timeIntervalSince(recovery)<45 {failure("Reopen your board to continue.");return}
        recovery=Date()
        cancelPresentation()
        loading=true
        if let u=w.url,Site.firstParty(u),!u.path.hasPrefix("/auth/"),w.reload() != nil{return}
        retry()
    }
    func webView(_ w:WKWebView,runJavaScriptAlertPanelWithMessage message:String,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping ()->Void) {
        guard w===web,!signingOut,!inFlightLogin,frame.isMainFrame,Site.firstParty(frame.address),dialog==nil else{completionHandler();return}
        dialog=SiteDialog(message:String(message.prefix(650)),accept:completionHandler,decline:nil)
    }
    func webView(_ w:WKWebView,runJavaScriptConfirmPanelWithMessage message:String,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping (Bool)->Void) {
        guard w===web,!signingOut,!inFlightLogin,frame.isMainFrame,Site.firstParty(frame.address),dialog==nil else{completionHandler(false);return}
        dialog=SiteDialog(message:String(message.prefix(650)),accept:{completionHandler(true)},decline:{completionHandler(false)})
    }
}

extension GraderSession:ASWebAuthenticationPresentationContextProviding {
    func presentationAnchor(for session:ASWebAuthenticationSession) -> ASPresentationAnchor {
        anchor ?? web.window ?? ASPresentationAnchor()
    }
}

extension GraderSession {
    var canUseApple:Bool { ready && !inFlightLogin && !signingOut && !logoutNeeded && !clearing }
    /// A plan nobody waits for may open the board by itself.
    var mayOpen:Bool { !signedOut && !showPlans && !options && PhoneSignIn.automatic }
    private func cancelApple() {
        signedOut=true
        showPlans=false
        subscriptions.cancel()
        PhoneNotices.shared.stop()           // both ways to sign out: this phone gets nothing any more
    }
    func quotePlans(for source:URL) {
        guard Site.firstParty(source),web.url?.host==source.host else{return}
        quoteTask?.cancel()
        quoteTask=Task { [weak self] in
            guard let prices=try? await SubscriptionAccess.prices(), !Task.isCancelled,
                  let self, let url=self.web.url, Site.firstParty(url),
                  url.host==source.host, url.path==source.path else{return}
            _=try? await self.web.callAsyncJavaScript(
                "if (typeof window.pgPrices === 'function') window.pgPrices(prices);",
                arguments:["prices":prices],in:nil,in:.page)
        }
    }
    /// The screen Apple's payment sheet is shown on.
    var presenter:UIViewController? {
        var top=web.window?.rootViewController
        while let next=top?.presentedViewController,!next.isBeingDismissed{top=next}
        return top
    }
    /// Tells a purchase state to the page that asked, and to no other. False when that page is gone or does not listen.
    @discardableResult func tell(_ state:PurchaseState,_ text:String,to asker:PageTicket) async -> Bool {
        await purchaseReply(state,text,to:asker)==true
    }
    /// false is a declined or superseded action. Only a missing listener on
    /// the same page may fall back to the native plans sheet.
    func purchaseReply(_ state:PurchaseState,_ text:String,to asker:PageTicket) async -> Bool? {
        guard let w=asker.web,w===web,asker.page==page,Site.firstParty(w.url) else{return false}
        do {
            let heard=try await w.callAsyncJavaScript(PurchasePage.tell,
                    arguments:["state":state.rawValue,"text":text,"attempt":asker.attempt ?? ""],in:nil,contentWorld:.page)
            guard w===web,asker.page==page,Site.firstParty(w.url) else{return false}
            return heard as? Bool
        }catch{return false}
    }
    func openPlans() {
        guard canUseApple,!showPlans else{return}
        showPlans=true
    }
    func appleAction(_ action:String, intent:String?=nil, plan:String?=nil, page asker:PageTicket?=nil) {
        guard !showPlans,!subscriptions.busy else{
            // Also "Open my board" while the board is on its way: that is the page's button for "restore".
            if let asker,action=="subscribe" || action=="restore"{Task{await subscriptions.answer(asker)}}
            return
        }
        // From a page only with a real tap of the last two seconds. A page that is turned away hears it, so its button comes back.
        let tapped=lastGesture.map{Date().timeIntervalSince($0)<2} ?? false
        guard canUseApple,asker==nil || tapped else{
            if let asker,action=="subscribe"{Task{await tell(.cancelled,"",to:asker)}}
            return
        }
        if asker != nil{lastGesture=nil}
        if action=="manage" {
            subscriptions.manage()
            return
        }
        guard action=="subscribe" || action=="restore" else{return}
        let destination=Site.purchasedBoard(intent),chosen=plan.flatMap(AccessPlan.init(rawValue:))
        if let asker,let chosen,action=="subscribe" {
            subscriptions.buyFromPage(asker,destination:destination,plan:chosen)
            return
        }
        subscriptions.prepare(destination:destination,restore:action=="restore",plan:chosen)
        showPlans=true
    }
    /// The app is on the screen again: a plan Apple has sold or a parent has approved meanwhile opens its board, and so does the plan of a
    /// phone that lost its session.
    func returned() async {
        await refreshApple()
        await subscriptions.collect(quiet:true,opened:true)
    }
    func refreshApple() async {
        guard canUseApple,!showPlans else{return}
        await subscriptions.refresh()
    }
    func memberCookie() async -> HTTPCookie? {
        let cookies=await dataStore.httpCookieStore.allCookies()
        let sessions=cookies.filter{$0.name=="cs2s" && Site.memberHost($0.domain) && $0.path=="/" &&
            $0.isHTTPOnly && $0.isSecure && ($0.expiresDate ?? .distantFuture)>Date()}
        return sessions.first{$0.domain==Site.callbackHost} ?? sessions.first{$0.value.hasPrefix("apple.")}
    }
    func installApple(_ cookie:HTTPCookie, destination:URL?, operation:UUID, replacing:String?=nil) async throws {
        let store=dataStore.httpCookieStore
        let previous=await memberCookie()
        guard canUseApple,operation==subscriptions.operation,
              previous?.value.hasPrefix("apple.") != false,previous==nil || previous?.domain==cookie.domain,
              // The incoming cookie may only replace the session that was here
              // when this exchange began. A new member can arrive even on first login.
              previous?.value==replacing,destination != nil || previous != nil else{throw AccessIssue.conflict}
        await store.setCookie(cookie)
        let current=await memberCookie()
        guard canUseApple,operation==subscriptions.operation,current?.value==cookie.value else{
            if current?.value==cookie.value {await store.delete(cookie)}
            throw AccessIssue.interrupted
        }
        signedOut=false
        if let destination {
            showPlans=false
            web.stopLoading()
            web.navigationDelegate=nil;web.uiDelegate=nil
            replaceBrowser()
            loading=true;welcome=true
            load(destination)
        }
    }
    /// Our server says that the plan of this session is over. The session stays: the board is asked for anew, and the server answers with its own
    /// screen for that. Not under a purchase, a restore or our own sheet, and not when a page asked with this session is on its way already.
    /// False if it was not the moment.
    func showEnded(_ prior:HTTPCookie, operation:UUID) async -> Bool {
        let current=await memberCookie()
        guard canUseApple,!showPlans,!subscriptions.busy,operation==subscriptions.operation,!web.isLoading,
              current?.value==prior.value,prior.value.hasPrefix("apple.") else{return false}
        web.navigationDelegate=nil;web.uiDelegate=nil
        replaceBrowser()
        loading=true
        load(Site.board())
        return true
    }
}
#if DEBUG && targetEnvironment(simulator)
extension GraderSession {
    /// Walks a purchase of the page up to Apple's own sheet, on the public page and without any account. Prints what the page was told.
    private func probeDirect() async {
        load(Site.publicRoot)
        for _ in 0..<80 {
            try? await Task.sleep(for:.milliseconds(500))
            if !loading,!web.isLoading,web.url != nil{break}
        }
        func js(_ body:String) async -> String {
            (try? await web.callAsyncJavaScript(body,arguments:[:],in:nil,contentWorld:.page)) as? String ?? "no answer"
        }
        let ask="window.webkit.messageHandlers.pgPurchase.postMessage({action:'subscribe',plan:'yearly',next:'/#/board?welcome=1&sports=&apps=&focus=board'}); return 'asked'"
        let said="return JSON.stringify(window.pgSaid)"
        report("flag "+(await js("const own=window.pgPurchase; window.pgSaid=[]; window.pgPurchase=m=>{window.pgSaid.push(m); if (typeof own==='function') own(m)}; return String(window.pgDirect)+' page '+typeof own")))
        report("without a tap "+(await js(ask)))
        try? await Task.sleep(for:.seconds(1))
        report("said "+(await js(said)))
        noteGesture()
        report("with a tap "+(await js(ask)))
        var last=""
        for _ in 0..<50 {
            try? await Task.sleep(for:.milliseconds(500))
            let now=await js(said)
            if now != last{last=now;report("said "+now+" sheet \(showPlans)")}
        }
        report("end busy \(subscriptions.busy) sheet \(showPlans)")
    }
    /// The notifications' side of the member page, signed out and up to the system's own question. No message is sent and nothing is registered.
    private func probeNotices() async {
        load(Site.memberRoot)
        for _ in 0..<80 {
            try? await Task.sleep(for:.milliseconds(500))
            if !loading,!web.isLoading,web.url != nil{break}
        }
        func js(_ body:String) async -> String {
            (try? await web.callAsyncJavaScript(body,arguments:[:],in:nil,contentWorld:.page)) as? String ?? "no answer"
        }
        // The answer as soon as it is there, and how long it took. A slow test Mac is not a silent app.
        func post(_ action:String,wait:Int=20) async -> String {
            let start=Date()
            _=await js("window.pgSaid=[];window.webkit.messageHandlers.pgPush.postMessage({action:'"+action+"'});return ''")
            var heard="[]"
            for _ in 0..<wait*2 {
                try? await Task.sleep(for:.milliseconds(500))
                heard=await js("return JSON.stringify(window.pgSaid)")
                if heard != "[]"{break}
            }
            return heard+String(format:" after %.1f s",Date().timeIntervalSince(start))
        }
        report("flag "+(await js("window.pgPush=m=>{window.pgSaid.push(m)};return String(window.pgPushOn)+' '+location.origin")))
        // Asked without the page: tells a system that does not answer from an answer the page did not get.
        let asked=Date()
        Task{
            let native=await PhoneNotices.shared.state()
            report("native "+native+String(format:" after %.1f s",Date().timeIntervalSince(asked)))
        }
        report("state "+(await post("state")))
        report("without a tap "+(await post("ask")))
        report("off "+(await post("off")))
        for path in ["/?#/picks","//example.com/#/ev","/?#scout/board?sport=nba&open=nba%7Cprizepicks%7C1"] {
            await openNotice(path)
            try? await Task.sleep(for:.seconds(1))
            report("page "+(web.url?.absoluteString ?? "none"))
        }
        noteGesture()
        report("with a tap "+(await post("ask",wait:4)))
        report("end")
    }
    private func report(_ line:String){print("PROBE "+line);fflush(stdout)}
}
#endif

// WebKit declares both values as always there. Before iOS 18.6 the source frame is missing for the first page an app loads, and reading it
// the plain way stops the app (developer.apple.com/forums/thread/806449). Asked for by name, a missing value is just nil.
extension WKNavigationAction {
    var source:WKFrameInfo? {value(forKey:"sourceFrame") as? WKFrameInfo}
}
extension WKFrameInfo {
    var address:URL? {(value(forKey:"request") as? URLRequest)?.url}
}
