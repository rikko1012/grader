import Foundation
import SwiftUI
import WebKit
import UniformTypeIdentifiers

@MainActor final class WeakBridge:NSObject,WKScriptMessageHandler {
    weak var owner:GraderSession?
    init(_ owner:GraderSession) {self.owner=owner}
    func userContentController(_ userContentController:WKUserContentController,didReceive message:WKScriptMessage) {
        guard let owner, message.name==PhoneBridge.name, message.webView === owner.web,
              message.frameInfo.isMainFrame, let source=message.frameInfo.request.url,
              (Site.firstParty(source) || Site.testOrigin(source)),source.host==owner.web.url?.host,
              let body=message.body as? [String:Any] else{return}
        if body["action"] as? String=="gesture"{owner.noteGesture();return}
        if body["action"] as? String=="settings"{owner.options=true;return}
        guard body["action"] as? String=="lab" else{return}
        if let input=body["study"] {
            guard let safe=Study.decode(input) else{return}
            owner.study=safe
        } else {owner.study = .empty}
    }
}

@MainActor final class GraderSession:NSObject,ObservableObject,WKNavigationDelegate,WKUIDelegate {
    @Published var options=false
    @Published var study:Study?
    @Published var loading=true
    @Published var signingIn=false
    @Published var issue:String?
    @Published var dialog:SiteDialog?
    @Published var share:URL?
    @Published var auxPage=false
    private var lastSiteURL:URL?
    private var loaded=false
    private var inFlightLogin=false
    private var signingOut=false
    private var lastGesture:Date?
    func noteGesture(){lastGesture=Date()}
    private var pending:String?
    private var recovery:Date?
    private var activeDownload:WKDownload?
    private var downloadPath:URL?
    private let control=UIRefreshControl()
    private let dataStore=WKWebsiteDataStore.default()
    lazy var web:WKWebView = {
        let config=WKWebViewConfiguration()
        config.websiteDataStore=dataStore
        config.allowsInlineMediaPlayback=true
        config.userContentController.add(WeakBridge(self),name:PhoneBridge.name)
        PhoneBridge.start(on:config.userContentController)
        let w=WKWebView(frame:.zero,configuration:config)
        w.allowsBackForwardNavigationGestures=true
        w.navigationDelegate=self
        w.uiDelegate=self
        w.isOpaque=false
        w.backgroundColor = .clear
        w.underPageBackgroundColor = UIColor(red:0.04,green:0.05,blue:0.065,alpha:1)
        w.scrollView.contentInsetAdjustmentBehavior = .never
        control.addTarget(self,action:#selector(refresh),for:.valueChanged)
        w.scrollView.refreshControl=control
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
        if flags.contains("--open-lab") {study = .empty}
        if flags.contains("--fixture") {
            let action=flags.first(where:{$0.hasPrefix("--screen=")})?.dropFirst(9) ?? "board"
            guard ["board","card","slips","more","edge","picks","lines","lab","tools","cs2","sport","potd","maps","compact","nfl","history","evidence","match","search"].contains(String(action)) else{return}
            load(URL(string:"http://127.0.0.1:8764/?screen=\(action)#/board?sport=\(action=="cs2" || action=="maps" ? "cs2":(action=="nfl" ? "nfl":"nba"))")!)
            return
        }
#endif
        await quickAction(route ?? "home")
    }
    private func hasMemberSession()async ->Bool {
        // Only check existence. WebKit owns the secure cookie and performs every authenticated request.
        let cookies=await dataStore.httpCookieStore.allCookies()
        return cookies.contains{$0.name=="cs2s" && $0.domain==Site.memberRoot.host && $0.isHTTPOnly && $0.isSecure && ($0.expiresDate ?? .distantFuture)>Date()}
    }
    func quickAction(_ route:String)async {
        if route=="lab"{study = .empty;if web.url != nil{return}}
        let member=await hasMemberSession()
        if member {load(Site.board(route));return}
        if Site.shortcuts[route] != nil {
            pending=route
            load(Site.login(for:route))
        }else{load(Site.publicRoot)}
    }
    private func load(_ target:URL) {
        guard Site.firstParty(target)||Site.testOrigin(target) else{return}
        issue=nil
        if target.path=="/auth/login" {inFlightLogin=true}
        if web.url==nil {loading=true}
        web.load(URLRequest(url:target,cachePolicy:.reloadRevalidatingCacheData,timeoutInterval:35))
    }
    @objc func refresh() {
        control.endRefreshing()
        issue=nil
        if signingIn || signingOut || inFlightLogin {return}
        guard let url=web.url,Site.firstParty(url) || Site.testOrigin(url),!url.path.hasPrefix("/auth/") else{
            load(lastSiteURL ?? Site.publicRoot);return
        }
        // Retain the open card, current filters and slip when the site can refresh in place.
        web.evaluateJavaScript("""
          (()=>{let b=document.querySelector('#u-hub [data-hub="refresh"]');
            if(!b||!b.getClientRects().length||b.disabled)return false;
            b.click();return true;})()
          """){[weak self] value,_ in
            guard let self,self.web.url==url else{return}
            if value as? Bool != true {self.web.reload()}
        }
    }

    func reset()async {
        web.stopLoading()
        issue=nil;lastSiteURL=nil;signingIn=false;inFlightLogin=false;signingOut=false;pending=nil;lastGesture=nil
        study=nil;auxPage=false;dialog?.cancel();dialog=nil
        loading=true;web.isHidden=true
        // A new WKWebView drops in-memory back-forward snapshots of the prior account.
        let old=web
        old.navigationDelegate=nil;old.uiDelegate=nil
        await dataStore.removeData(ofTypes:WKWebsiteDataStore.allWebsiteDataTypes(),modifiedSince:.distantPast)
        replaceBrowser()
        load(Site.publicRoot)
    }
    @Published var revision=0
    private func replaceBrowser() {
        let config=web.configuration
        let w=WKWebView(frame:.zero,configuration:config)
        w.navigationDelegate=self;w.uiDelegate=self;w.allowsBackForwardNavigationGestures=true
        w.isOpaque=false;w.backgroundColor = .clear;w.underPageBackgroundColor=web.underPageBackgroundColor
        w.scrollView.contentInsetAdjustmentBehavior = .never
        w.scrollView.refreshControl=control
        web=w;revision+=1
    }
    func goBack() {
        if signingIn {cancelLogin();return}
        if web.canGoBack {web.goBack()}else{Task{await quickAction("home")}}
    }
    func cancelLogin() {
        inFlightLogin=false;signingIn=false;pending=nil;web.stopLoading()
        web.navigationDelegate=nil;web.uiDelegate=nil;replaceBrowser()
        load(lastSiteURL ?? Site.publicRoot)
    }
    func retry(){
        issue=nil;loading=true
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
        let fromSite=Site.firstParty(action.sourceFrame.request.url) || Site.testOrigin(action.sourceFrame.request.url)
        if action.shouldPerformDownload && fromSite && (Site.firstParty(u) || u.scheme=="blob"){
            decisionHandler(.download);return
        }
        if Site.firstParty(u) || Site.testOrigin(u) {
            if u.path=="/auth/login" {
                inFlightLogin=true
                if URLComponents(url:u,resolvingAgainstBaseURL:false)?.queryItems?.contains(where:{$0.name=="next"}) != true,
                   u.host==Site.publicRoot.host,w.url?.path=="/",w.url?.query==nil {
                    decisionHandler(.cancel);load(Site.login(for:pending ?? "board"));return
                }
            }
            // The server expires its own cookie. An ordinary sign-out must preserve preferences
            // and drafts. Replace just the navigation history after the server confirms sign-out.
            if u.path=="/auth/logout" { signingOut=true;pending=nil;lastGesture=nil }

            if newWindow {decisionHandler(.cancel);w.load(action.request);return}
            decisionHandler(.allow);return
        }
        let allowedSSO=["appleid.apple.com","accounts.google.com","discord.com","login.live.com"].contains(u.host?.lowercased() ?? "")
        if inFlightLogin && Site.https(u) && (Site.provider(u) || allowedSSO) && !u.path.lowercased().hasPrefix("/checkout") {
            signingIn=true
            if newWindow {decisionHandler(.cancel);w.load(action.request)} else{decisionHandler(.allow)}
            return
        }
        if u.scheme=="blob" && fromSite {decisionHandler(.download);return}
        // Only user-opened external links leave the app. Never forward a WebKit cookie or authorization header.
        decisionHandler(.cancel)
        let intentional=userTap || lastGesture.map{Date().timeIntervalSince($0)<2}==true
        if fromSite && intentional &&
            (Site.https(u) || ["mailto","tel","prizepicks","underdog","discord"].contains(u.scheme?.lowercased() ?? "")) {
            lastGesture=nil
            UIApplication.shared.open(u,options:[:]){[weak self] ok in
                if !ok {self?.dialog=SiteDialog(message:"This destination could not be opened on this iPhone.",accept:{},decline:nil)}
            }
        } else if inFlightLogin {
            dialog=SiteDialog(message:"This sign-in option needs an external app. Use your membership email to continue.",accept:{},decline:nil)
        }
    }
    func webView(_ w:WKWebView,decidePolicyFor response:WKNavigationResponse,decisionHandler:@escaping (WKNavigationResponsePolicy)->Void){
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
        issue=nil;loading=false
        if let u=w.url, Site.firstParty(u), !u.path.hasPrefix("/auth/"){
            if signingOut {
                signingOut=false
                loading=true
                Task { [weak self,weak w] in
                    guard let self, let w, self.web===w else{return}
                    let remains=await self.hasMemberSession()
                    guard self.web===w else{return}
                    if remains {self.failure("Sign-out did not finish. Reconnect and try again.");return}
                    w.stopLoading();w.navigationDelegate=nil;w.uiDelegate=nil
                    self.lastSiteURL=nil;self.replaceBrowser();self.load(Site.publicRoot)
                }
                return
            }
            signingIn=false;inFlightLogin=false;pending=nil
            auxPage=Site.showsBack(u)
            if u.path=="/" && u.query==nil {lastSiteURL=u}
        }
    }
    func webView(_ w:WKWebView,didFinish navigation:WKNavigation!) {
        guard w===web else{return}
        control.endRefreshing();loading=false;issue=nil
        if Site.firstParty(w.url),w.url?.path=="/",w.url?.query==nil{lastSiteURL=w.url}
    }
    private func failure(_ message:String) {
        loading=false;issue=message;control.endRefreshing();signingIn=false;inFlightLogin=false;signingOut=false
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
        guard w===web else{return}
        if let recovery, Date().timeIntervalSince(recovery)<45 {failure("Reopen your board to continue.");return}
        recovery=Date()
        if let u=w.url,Site.firstParty(u),!u.path.hasPrefix("/auth/") {w.reload()}else{retry()}
    }
    func webView(_ w:WKWebView,runJavaScriptAlertPanelWithMessage message:String,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping ()->Void) {
        guard frame.isMainFrame,Site.firstParty(frame.request.url)||Site.provider(frame.request.url ?? Site.publicRoot),dialog==nil else{completionHandler();return}
        dialog=SiteDialog(message:String(message.prefix(650)),accept:completionHandler,decline:nil)
    }
    func webView(_ w:WKWebView,runJavaScriptConfirmPanelWithMessage message:String,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping (Bool)->Void) {
        guard frame.isMainFrame,Site.firstParty(frame.request.url),dialog==nil else{completionHandler(false);return}
        dialog=SiteDialog(message:String(message.prefix(650)),accept:{completionHandler(true)},decline:{completionHandler(false)})
    }
}

struct SiteDialog:Identifiable {
    let id=UUID()
    let message:String
    let accept:()->Void
    let decline:(()->Void)?
    func cancel(){(decline ?? accept)()}
}

extension GraderSession:WKDownloadDelegate {
    func webView(_ webView:WKWebView,navigationAction:WKNavigationAction,didBecome download:WKDownload){
        download.delegate=self
    }
    func webView(_ webView:WKWebView,navigationResponse:WKNavigationResponse,didBecome download:WKDownload){
        download.delegate=self
    }
    func download(_ download:WKDownload,decideDestinationUsing response:URLResponse,suggestedFilename name:String,completionHandler:@escaping(URL?)->Void){
        let ext=(name as NSString).pathExtension.lowercased()
        guard ["png","jpeg","jpg","pdf","csv","json","txt","webp"].contains(ext),
              response.expectedContentLength<=25_000_000,activeDownload==nil else{completionHandler(nil);return}
        let path=FileManager.default.temporaryDirectory.appendingPathComponent("PropGrader-"+UUID().uuidString).appendingPathExtension(ext)
        activeDownload=download;downloadPath=path;completionHandler(path)
    }
    func downloadDidFinish(_ download:WKDownload) {
        guard download===activeDownload else{return}
        defer{downloadPath=nil;activeDownload=nil}
        guard let path=downloadPath else{return}
        let size=(try? path.resourceValues(forKeys:[.fileSizeKey]).fileSize) ?? 0
        guard (1...25_000_000).contains(size),share==nil else{
            try? FileManager.default.removeItem(at:path)
            dialog=SiteDialog(message:"This file could not be shared. Try a smaller export.",accept:{},decline:nil)
            return
        }
        share=path
    }
    func download(_ download:WKDownload,didFailWithError error:Error,resumeData:Data?){
        if download===activeDownload{if let downloadPath{try? FileManager.default.removeItem(at:downloadPath)};downloadPath=nil;activeDownload=nil}
    }
}
