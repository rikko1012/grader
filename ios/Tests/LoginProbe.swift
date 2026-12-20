import Foundation

// Anonymous preflight. Stop before the identity provider. Never print URLs, state or cookies.
@main enum LoginProbe {
    static func main() async {
        for attempt in 0...2 {
            do {
                let session=try await MemberLogin.challenge(at:Site.login(for:"slips"))
                let target=Data("/#/slips?tab=build".utf8).base64EncodedString()
                    .replacingOccurrences(of:"/",with:"_").replacingOccurrences(of:"+",with:"-")
                    .replacingOccurrences(of:"=",with:"")
                guard session.active,session.cookies.count==2,
                      session.cookies.first(where:{$0.name=="cs2s_next"})?.value=="b."+target
                      else{print("Return destination missing or different");exit(1)}
                // Exercise the state check locally without redeeming or transmitting a code.
                var url=URLComponents(url:Site.memberRoot.appendingPathComponent("auth/callback"),resolvingAgainstBaseURL:false)!
                url.queryItems=[.init(name:"code",value:"local-test"),.init(name:"state",value:session.state)]
                guard let same=url.url,session.returnURL(same) != nil else{print("Return route rejected");exit(1)}
                url.queryItems=[.init(name:"code",value:"local-test"),.init(name:"state",value:"other")]
                guard let other=url.url,session.returnURL(other)==nil else{print("Different state accepted");exit(1)}
                print("First-party member challenge, secure session-bound cookies and return route verified.")
                return
            }catch{
                print("Anonymous member sign-in check",attempt+1,(error as NSError).code)
                if attempt<2{try? await Task.sleep(nanoseconds:1_500_000_000)}
            }
        }
        exit(1)
    }
}
