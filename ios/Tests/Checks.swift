import Foundation
@main enum Checks {
    static func main() throws {
        precondition(Site.publicRoot.absoluteString=="https://propsgrader.com/")
        precondition(Site.board().absoluteString=="https://cs2-scout.onrender.com/#/board?sport=all")
        precondition(Site.showsBack(URL(string:"https://propsgrader.com/terms")!))
        precondition(Site.showsBack(URL(string:"https://propsgrader.com/?view=classic#moneylines")!))
        precondition(!Site.showsBack(Site.board()))
        precondition(!Site.showsBack(Site.login(for:"board")))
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
        precondition(Site.provider(URL(string:"https://api.whop.com/oauth/authorize")!))
        precondition(!Site.provider(URL(string:"https://whop.com.example.com/")!))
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
        precondition(decoded.count==6 && decoded[1].value=="a&next=/+" && study.link!.host=="propsgrader.com")
        msg["target"]=false
        precondition(Study.decode(msg)==nil && Study.empty.link==nil)
        msg["target"]=1
        msg["samples"]=Array(repeating:["label":"Game","value":0] as [String:Any],count:51)
        precondition(Study.decode(msg)==nil)
        print("Site routing, member entry, external link boundaries, launch shortcuts, line changes, ties and native share-link tests passed.")
    }
}
