import Foundation

// Use only the login challenge the live site issued. The redirect to Whop is opened by the
// system authentication browser, never by URLSession. No existing account cookies are sent.
private final class FirstRedirect:NSObject,URLSessionTaskDelegate,@unchecked Sendable {
    func urlSession(_ session:URLSession,task:URLSessionTask,willPerformHTTPRedirection response:HTTPURLResponse,
                    newRequest request:URLRequest,completionHandler:@escaping @Sendable (URLRequest?)->Void){
        completionHandler(nil)
    }
}

struct MemberLogin {
    let authorize:URL
    let state:String
    let cookies:[HTTPCookie]
    private let issued:Date
    private var expires:Date {issued.addingTimeInterval(15*60)}
    var active:Bool {expires>Date() && cookies.allSatisfy{($0.expiresDate ?? expires)>Date()}}

    static func challenge(at origin:URL)async throws ->MemberLogin{
        guard Site.https(origin),origin.host==Site.callbackHost,origin.path=="/auth/login",
              origin.fragment==nil else{throw URLError(.badURL)}
        let config=URLSessionConfiguration.ephemeral
        config.urlCache=nil
        config.urlCredentialStorage=nil
        config.httpCookieAcceptPolicy = .onlyFromMainDocumentDomain
        config.httpShouldSetCookies=true
        config.timeoutIntervalForResource=30
        let client=URLSession(configuration:config,delegate:FirstRedirect(),delegateQueue:nil)
        defer{client.invalidateAndCancel()}
        var request=URLRequest(url:origin,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:25)
        request.mainDocumentURL=origin
        let issued=Date()
        let (_,response)=try await client.data(for:request)
        guard let response=response as? HTTPURLResponse,response.statusCode==302,response.url==origin,
              let path=response.value(forHTTPHeaderField:"Location"), let authorize=URL(string:path),
              let state=Site.loginState(authorize) else{throw URLError(.badServerResponse)}
        // Only the two short-lived cookies set by this same server request can move to its WebKit store.
        let allowed:Set<String>=["cs2s_pkce","cs2s_next"]
        let cookies=(config.httpCookieStorage?.cookies(for:origin) ?? []).filter{
            allowed.contains($0.name) && $0.domain==Site.callbackHost && $0.path=="/"
                && $0.isHTTPOnly && $0.isSecure && !$0.value.isEmpty
        }
        guard cookies.count==2,Set(cookies.map(\.name))==allowed else{throw URLError(.cannotParseResponse)}
        return MemberLogin(authorize:authorize,state:state,cookies:cookies,issued:issued)
    }
    func returnURL(_ url:URL) -> URL? {
        guard active else{return nil}
        return Site.completion(url,expected:state)
    }
}
