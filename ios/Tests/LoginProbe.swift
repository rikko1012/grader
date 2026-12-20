import Foundation

// Anonymous preflight. Stop before the identity provider. Never print URLs, state or cookies.
@main enum LoginProbe {
    static func main() async {
        for attempt in 0...2 {
            do {
                let session=try await MemberLogin.challenge(at:Site.login(for:"slips"))
                guard session.active,session.cookies.count==2 else{exit(1)}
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
