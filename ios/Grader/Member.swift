import SwiftUI
import WebKit
import CryptoKit

/// Only first-party reads go through this client. Never forward a member credential on redirect.
final class DirectOnly: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session:URLSession,task:URLSessionTask,
                    willPerformHTTPRedirection response:HTTPURLResponse,newRequest request:URLRequest,
                    completionHandler:@escaping (URLRequest?)->Void) {completionHandler(nil)}
}
enum MemberHost {
    // Host-only cookie issued by the current canonical Whop callback. See whop_auth.login_origin_redirect.
    static let origin=URL(string:"https://cs2-scout.onrender.com")!
    static let login=URL(string:"https://propsgrader.com/auth/login")!
    static func allows(_ url:URL?) -> Bool {
        guard let u=url,u.scheme=="https",let h=u.host?.lowercased(), u.user==nil,u.password==nil,u.port==nil || u.port==443 else{return false}
        if h==origin.host || h=="propsgrader.com" {
            return ["/auth/login","/auth/callback"].contains(u.path)
        }
        return (h=="whop.com" || h.hasSuffix(".whop.com")) && !u.path.hasPrefix("/checkout")
    }
}
@MainActor
final class MemberStore: ObservableObject {
    @Published var connected=false
    @Published var checking=false
    @Published var sessionMessage:String?
    @Published var sport="nfl"
    @Published var live=[ResearchLine]()
    @Published var busy=false
    @Published var errorText:String?
    @Published var lastChecked:Date?
    @Published var skipped=0
    @Published var favorites:Set<String> {
        didSet {UserDefaults.standard.set(Array(favorites),forKey:"saved-players-v1")}
    }
    let examples=ResearchLine.bundled()
    private var epoch=UUID()
    private var authEpoch=UUID()
    private let vault=WKWebsiteDataStore.default()
    private let client:URLSession
    private var etag:String?
    private var sessionTag:String?
    var nextExpiry:Date? {live.lazy.map(\.expiresAt).min()}
    func pruneExpired(now:Date=Date()){
        guard let expiry=nextExpiry, expiry<=now else{return}
        let before=live.count
        live.removeAll{$0.expiresAt<=now}
        skipped+=before-live.count
    }
    init() {
        favorites=Set(UserDefaults.standard.stringArray(forKey:"saved-players-v1") ?? [])
        let config=URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies=false
        config.httpCookieStorage=nil
        config.urlCache=nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest=20
        config.timeoutIntervalForResource=30
        client=URLSession(configuration:config,delegate:DirectOnly(),delegateQueue:nil)
    }
    var active:[ResearchLine]{connected ? live:examples.filter{$0.sport==sport}}
    var sports:[String]{connected ? Sport.all:Sport.demo}
    func toggle(_ line:ResearchLine) {
        let k=line.playerKey
        if favorites.contains(k){favorites.remove(k)}else{favorites.insert(k)}
    }
    private func memberCookie()async throws -> HTTPCookie {
        let cookies=await vault.httpCookieStore.allCookies()
        guard let cookie=cookies.first(where:{
            $0.name=="cs2s" && $0.domain==MemberHost.origin.host && $0.isSecure &&
            $0.isHTTPOnly && ($0.expiresDate ?? Date.distantFuture)>Date()
        }) else {throw DataIssue.signIn}
        return cookie
    }
    // Only an opaque equality marker lives alongside Watchlist. No cookie is copied to preferences.
    private func tag(_ cookie:HTTPCookie)->String {
        Data(SHA256.hash(data:Data(("watchlist-v1|"+cookie.value).utf8))).base64EncodedString()
    }
    private func request(_ path:String,_ query:[URLQueryItem]=[],cached:String?=nil)async throws -> (Data,HTTPURLResponse) {
        let cookie=try await memberCookie()
        guard let sessionTag,sessionTag==tag(cookie),!Task.isCancelled else {throw DataIssue.expired}
        guard var parts=URLComponents(url:MemberHost.origin.appendingPathComponent(path),resolvingAgainstBaseURL:false) else{throw DataIssue.invalid}
        if !query.isEmpty{parts.queryItems=query}
        guard let url=parts.url,url.host==MemberHost.origin.host,url.scheme=="https" else{throw DataIssue.invalid}
        var req=URLRequest(url:url)
        req.allHTTPHeaderFields=HTTPCookie.requestHeaderFields(with:[cookie])
        req.setValue("application/json",forHTTPHeaderField:"Accept")
        if let cached { req.setValue(cached,forHTTPHeaderField:"If-None-Match") }
        let (data,raw)=try await client.data(for:req)
        guard let res=raw as? HTTPURLResponse,res.url?.host==MemberHost.origin.host else{throw DataIssue.invalid}
        switch res.statusCode {
        case 200,304: return(data,res)
        case 401,403:throw DataIssue.expired
        case 429,503:throw DataIssue.busy
        default:throw DataIssue.unavailable
        }
    }
    func verify(silent:Bool=false) async {
        let id=UUID();authEpoch=id;checking=true
        defer{if authEpoch==id {checking=false}}
        if !silent {sessionMessage=nil}
        do {
            let login=try await memberCookie()
            guard id==authEpoch else{return}
            let fresh=tag(login)
            sessionTag=fresh
            let (data,_)=try await request("auth/me")
            guard id==authEpoch else{return}
            let who=try JSONSerialization.jsonObject(with:data) as? JObject
            guard who?["signed_in"] as? Bool==true,who?["member"] as? Bool==true else{throw DataIssue.signIn}
            let defaults=UserDefaults.standard
            let previous=defaults.string(forKey:"saved-session-v1")
            favorites=SavedPlayers.scoped(favorites,previousSession:previous,activeSession:fresh)
            if previous != fresh {defaults.removeObject(forKey:"last-live-sport")}
            defaults.set(fresh,forKey:"saved-session-v1")
            invalidate();connected=true;sessionMessage=nil
            sport=UserDefaults.standard.string(forKey:"last-live-sport").flatMap{Sport.all.contains($0) ? $0 : nil} ?? "nba"
            await refresh()
        } catch {
            if authEpoch==id {
                if !silent || connected {sessionMessage=(error as? DataIssue)?.errorDescription ?? DataIssue.offline.errorDescription}
                leave()
            }
        }
    }
    private func invalidate() {
        epoch=UUID();live=[];errorText=nil;lastChecked=nil;skipped=0;etag=nil;busy=false
    }
    func leave() {
        invalidate()
        sessionTag=nil
        // On a cold offline launch saved live entries stay inaccessible until reauthentication.
        if connected {
            favorites=SavedPlayers.scoped(favorites,previousSession:nil,activeSession:nil)
            UserDefaults.standard.removeObject(forKey:"saved-session-v1")
            UserDefaults.standard.removeObject(forKey:"last-live-sport")
        }
        connected=false;sport="nfl"
    }
    func clear()async {
        authEpoch=UUID();checking=true;leave();sessionMessage=nil
        favorites.removeAll()
        UserDefaults.standard.removeObject(forKey:"last-live-sport")
        UserDefaults.standard.removeObject(forKey:"saved-session-v1")
        await vault.removeData(ofTypes:WKWebsiteDataStore.allWebsiteDataTypes(),modifiedSince:.distantPast)
        checking=false
    }
    func selectSport(_ value:String) async {
        guard sport != value, sports.contains(value) else{return}
        sport=value;invalidate()
        if connected{
            UserDefaults.standard.set(value,forKey:"last-live-sport")
            await refresh()
        }
    }
    func refresh()async {
        guard connected,!busy else{return}
        busy=true
        let id=UUID(), key=sport
        epoch=id
        defer{if id==epoch{busy=false}}
        do {
            let (data,res)=try await request("api/upgrade/board",[.init(name:"sport",value:key)],cached:etag)
            guard id==epoch, connected, sport==key else{return}
            if res.statusCode==304,etag != nil {
                pruneExpired()
            } else {
                let batch=try await Task.detached(priority:.userInitiated){try ResearchBatch.read(data,sport:key)}.value
                guard id==epoch,connected,sport==key else{return}
                live=batch.lines; skipped=batch.skipped; pruneExpired()
                etag=res.value(forHTTPHeaderField:"ETag")
            }
            lastChecked=Date();errorText=nil
        } catch {
            guard id==epoch else{return}
            if let reason=error as? DataIssue {
                if reason == .expired || reason == .signIn {sessionMessage=reason.errorDescription;leave();return}
                // /board deliberately answers 404 for non-members and unavailable sports alike.
                if reason == .unavailable {
                    if let (d,_)=try? await request("auth/me"),let v=try? JSONSerialization.jsonObject(with:d) as? JObject, v["member"] as? Bool != true, id==epoch {
                        sessionMessage=DataIssue.expired.errorDescription;leave();return
                    }
                }
            }
            guard id==epoch else{return}
            invalidate();errorText=(error as? DataIssue)?.errorDescription ?? DataIssue.offline.errorDescription
        }
    }
    func history(for line:ResearchLine)async throws -> [ResultPoint] {
        if line.isExample{return line.games}
        guard connected,sport==line.sport,let book=line.platform,let id=line.rowID else{throw DataIssue.expired}
        let (data,_)=try await request("api/upgrade/line",[.init(name:"sport",value:line.sport),.init(name:"book",value:book),.init(name:"id",value:id)])
        guard connected,sport==line.sport else{throw DataIssue.expired}
        guard line.expiresAt>Date(),live.contains(where:{$0.id==line.id}) else{throw DataIssue.moved}
        return try ResearchBatch.results(data,matching:line)
    }
}

struct MemberLogin:UIViewRepresentable {
    let finish:(Bool,String?)->Void
    func makeCoordinator()->Delegate{Delegate(finish:finish)}
    func makeUIView(context:Context)->WKWebView {
        let config=WKWebViewConfiguration()
        config.websiteDataStore = .default()
        let web=WKWebView(frame:.zero,configuration:config)
        web.navigationDelegate=context.coordinator
        web.load(URLRequest(url:MemberHost.login))
        return web
    }
    func updateUIView(_ view:WKWebView,context:Context){}
    static func dismantleUIView(_ view:WKWebView,coordinator:Delegate) {
        view.navigationDelegate=nil; view.stopLoading()
    }
    @MainActor final class Delegate:NSObject,WKNavigationDelegate {
        let finish:(Bool,String?)->Void

        var complete=false
        init(finish:@escaping (Bool,String?)->Void){self.finish=finish}
        func deliver(_ success:Bool,_ note:String?){
            guard !complete else{return}; complete=true
            DispatchQueue.main.async{ self.finish(success,note) }
        }
        func webView(_ web:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
            guard action.targetFrame?.isMainFrame != false else{decisionHandler(.allow);return}
            let u=action.request.url

            if let u,u.host==MemberHost.origin.host,u.scheme=="https",u.user==nil,u.password==nil,u.port==nil || u.port==443,u.path=="/" || u.path.isEmpty {
                decisionHandler(.cancel)
                let ok = !(URLComponents(url:u,resolvingAgainstBaseURL:false)?.queryItems?.contains{$0.name=="signin_error"} ?? false)
                deliver(ok,ok ? nil:"Sign-in did not complete. Use your membership email to try again.")
            }else if MemberHost.allows(u),action.targetFrame != nil {decisionHandler(.allow)}
            else{decisionHandler(.cancel);deliver(false,"Use your Whop email code to sign in. Other sign-in options may open an outside service.")}
        }
        func webView(_ web:WKWebView,didFailProvisionalNavigation nav:WKNavigation!,withError error:Error){
            if (error as NSError).code != NSURLErrorCancelled {deliver(false,"The sign-in page could not load. Check your connection and try again.")}
        }
        func webView(_ web:WKWebView,didFail nav:WKNavigation!,withError error:Error){
            if (error as NSError).code != NSURLErrorCancelled {deliver(false,"Sign-in was interrupted. Try again.")}
        }
    }
}
