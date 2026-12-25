import Foundation
@main enum Checks {
    static func main() throws {
        var choices:[String]=[]
        let confirm=SiteDialog(message:"confirm",accept:{choices.append("yes")},decline:{choices.append("no")})
        confirm.cancel();confirm.accept();confirm.decline?()
        let notice=SiteDialog(message:"notice",accept:{choices.append("done")},decline:nil)
        notice.accept();notice.cancel()
        precondition(choices==["no","done"])
        precondition(Site.publicRoot.absoluteString=="https://propsgrader.com/")
        precondition(Site.board().absoluteString=="https://cs2-scout.onrender.com/#/board")
        precondition(Site.showsBack(URL(string:"https://propsgrader.com/terms")!))
        precondition(Site.showsBack(URL(string:"https://propsgrader.com/?view=classic#moneylines")!))
        precondition(!Site.showsBack(Site.board()))
        precondition(!Site.showsBack(Site.login(for:"board")))
        precondition(Site.purchaseRoot(environment:"Production")==Site.memberRoot)
        precondition(Site.purchaseRoot(environment:"Sandbox")==Site.memberRoot)
        for unknown in ["","Xcode","staging","sandbox","Production/"] {
            precondition(Site.purchaseRoot(environment:unknown)==nil)
        }
        // Apple says nothing about the app: the purchase goes on, with the question the receipt's name points to.
        precondition(Site.storeName(apple:nil,receipt:"sandboxReceipt")=="Sandbox")
        precondition(Site.storeName(apple:"Unknown",receipt:"sandboxReceipt")=="Sandbox")
        precondition(Site.storeName(apple:nil,receipt:"receipt")=="Production")
        precondition(Site.storeName(apple:nil,receipt:nil)=="Production")
        precondition(Site.storeName(apple:"Sandbox",receipt:"receipt")=="Sandbox")
        precondition(Site.storeName(apple:"Production",receipt:"sandboxReceipt")=="Production")
        precondition(!Site.firstParty(URL(string:"https://sandbox.propsgrader.com/")!))
        let intent="/#/board?welcome=1&sports=nba,nfl&apps=underdog,prizepicks&focus=form"
        precondition(Site.purchasedBoard(intent).absoluteString=="https://cs2-scout.onrender.com"+intent)
        for invalid in ["https://example.com/", "/auth/callback", "//example.org", intent+"&redirect=x", intent+"\n", "/#/board?welcome=1&sports=&apps=&focus=%2f"]{
            precondition(Site.purchasedBoard(invalid)==Site.board())
        }
        precondition(Site.board("slips").fragment=="/slips?tab=build")
        for name in ["board","slips","edge","picks"] {
            let next=URLComponents(url:Site.login(for:name),resolvingAgainstBaseURL:false)!.queryItems!.first!
            precondition(next.name=="next" && next.value=="/#"+Site.shortcuts[name]!)
        }
        for path in ["/","/auth/login","/auth/callback","/#/board?sport=all","/#/slips","/#/picks","/#/tools?v3=potd","/#/tools","/#/ev","/#/arb","/#/books","/#/record","/reviews","/sports","/lol","/privacy","/terms","/contact","/?view=classic#moneylines"]{
            precondition(Site.firstParty(URL(string:"https://propsgrader.com"+path)))
            precondition(Site.firstParty(URL(string:"https://cs2-scout.onrender.com"+path)))
        }
        for spoof in ["https://propsgrader.com.example.com/","https://someone@propsgrader.com/","http://propsgrader.com/","https://cs2-scout.onrender.com:444/","file:///etc/","javascript:alert(1)","https://foo.onrender.com","https://propsgrader.com@example.net"]{
            precondition(!Site.firstParty(URL(string:spoof)))
        }

        // An authorization redirect is accepted only from the selected first-party login challenge.
        let expected="checked-state-123"
        let origin="https://api.whop.com/oauth/authorize"
        let auth=origin+"?state="+expected+"&client_id=app&response_type=code&code_challenge_method=S256&code_challenge="+String(repeating:"a",count:43)+"&redirect_uri=https%3A%2F%2Fcs2-scout.onrender.com%2Fauth%2Fcallback"
        precondition(Site.loginState(URL(string:auth)!)==expected)
        for wrong in [auth+"&state=b",auth.replacingOccurrences(of:"api.whop.com",with:"api.whop.com.example.org"),
                      auth.replacingOccurrences(of:"S256",with:"plain"),auth.replacingOccurrences(of:"%2Fcallback",with:"%2Fother"),
                      auth.replacingOccurrences(of:"https://",with:"http://")]{
            precondition(Site.loginState(URL(string:wrong)!)==nil)
        }
        let reply="https://cs2-scout.onrender.com/auth/callback?code=a%2Bb%26c&state="+expected
        precondition(Site.exactItems(Site.completion(URL(string:reply)!,expected:expected)!)?["code"]=="a+b&c")
        for wrong in [reply+"&code=other",reply+"&state="+expected,reply+"&error=expired",reply+"#bad",reply+"/",
                      reply.replacingOccurrences(of:"onrender.com",with:"onrender.com.example.com"),
                      reply.replacingOccurrences(of:"callback?",with:"logout?"),reply.replacingOccurrences(of:"checked",with:"changed")]{
            precondition(Site.completion(URL(string:wrong)!,expected:expected)==nil)
        }
        for prohibited in ["//other.com","/admin","/auth/logout","/api/who","https://example.com","/?token=not-a-route"] {
            var route=URLComponents(string:"https://propsgrader.com/auth/login")!
            route.queryItems=[.init(name:"next",value:prohibited)]
            precondition(Site.signInTarget(route.url!,for:nil)==Site.login(for:"board"))
        }
        precondition(!Site.testOrigin(URL(string:"http://127.0.0.1:8764/")))
        let samples:[Double]=[4,5,5,6,7]
        precondition(Split(samples,line:5)?.ties==2 && Split(samples,line:5)?.above==2 && Split(samples,line:5)?.below==1)
        precondition(Split([],line:0)==nil)
        precondition(Split.numbers("7 -2.5, 0 2")==[7,-2.5,0,2])
        precondition(Split.numbers("inf")==nil && Split.numbers("nan")==nil && Split.numbers("500000")==nil)
        precondition(Split.numbers(Array(repeating:"0",count:51).joined(separator:" "))==nil)
        precondition(Split.windows(20)==[5,10,20] && Split.windows(7)==[5,7] && Split.windows(0).isEmpty)
        var msg:[String:Any]=["title":"test","subtitle":"Full game","target":5.5,"samples":[["label":"Game","value":0]],"sport":"nba","player":"a&next=/+","stat":"ast","period":"game","book":"ud"]
        let study=Study.decode(msg)!
        precondition(study.samples.count==1 && study.samples[0].value==0 && Site.firstParty(study.link))
        let decoded=URLComponents(url:study.link!,resolvingAgainstBaseURL:false)!.queryItems!
        precondition(decoded.count==6 && decoded[1].value=="a&next=/+" && study.link!.host==Site.callbackHost)
        precondition(Site.sharedLine(study.link!)==study.link!)
        let webLine=study.link!.absoluteString.replacingOccurrences(of:Site.callbackHost,with:"propsgrader.com")
        let deep=URL(string:webLine)!
        precondition(Site.sharedLine(deep)==study.link!)
        let login=Site.signInTarget(URL(string:"https://propsgrader.com/auth/login")!,for:deep)
        precondition(Site.exactItems(login)?["next"]=="/?"+study.link!.query!)
        for wrong in [webLine+"&token=abc",webLine+"&player=other",webLine+"#/ev",webLine.replacingOccurrences(of:"line=5.5",with:"line=NaN"),webLine.replacingOccurrences(of:"propsgrader.com",with:"example.com")]{
            precondition(Site.sharedLine(URL(string:wrong)!)==nil)
        }
        msg["target"]=7
        msg["historyNote"]="Regulation only"
        precondition(Study.decode(msg)?.link?.query?.hasSuffix("&line=7")==true && Study.decode(msg)?.historyNote=="Regulation only")
        msg["target"]=false
        precondition(Study.decode(msg)==nil && Study.empty.link==nil)
        msg["target"]=1
        msg["samples"]=Array(repeating:["label":"Game","value":0] as [String:Any],count:51)
        precondition(Study.decode(msg)==nil)
        print("Site routing, member entry, external link boundaries, launch shortcuts, line changes, ties and native share-link tests passed.")
    }
}
