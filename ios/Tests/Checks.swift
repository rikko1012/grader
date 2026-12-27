import Foundation
import JavaScriptCore
@main enum Checks {
    // Everything about buying that needs no StoreKit.
    static func purchases() {
        // The page's six words, letter for letter.
        precondition(PurchaseState.allCases.map(\.rawValue)==["checking","confirm","opening","pending","cancelled","failed"])
        precondition(AccessPlan.allCases.map(\.product)==["com.propsgrader.ios.pro.monthly","com.propsgrader.ios.pro.yearly"])
        precondition(AccessPlan.allCases.allSatisfy{AccessPlan(product:$0.product)==$0})
        for other in ["weekly","","Yearly","com.propsgrader.ios.pro.yearly"] {precondition(AccessPlan(rawValue:other)==nil)}
        precondition(AccessPlan(product:"com.propsgrader.ios.pro.weekly")==nil)
        precondition(AccessPlan.monthly.price("$19.99")=="$19.99 a month" && AccessPlan.yearly.price("$199.99")=="$199.99 a year")
        for (plan,start,often) in [(AccessPlan.monthly,"$19.99 a month","Renews every month"),(AccessPlan.yearly,"$199.99 a year","Renews every year")] {
            let terms=plan.terms(plan == .monthly ? "$19.99":"$199.99")
            precondition(terms.hasPrefix(start) && terms.contains(often) && terms.contains("until you cancel") && terms.contains("at least 24 hours before it renews"))
        }
        // A month's share of the year, in the App Store's own currency and never rounded down.
        func share(_ price:String,_ code:String)->String? {
            AccessPlan.perMonth(ofYear:Decimal(string:price)!,style:.currency(code:code).locale(Locale(identifier:"en_US")))
        }
        precondition(share("199.99","USD")=="$16.67",share("199.99","USD") ?? "none")
        precondition(share("240","USD")=="$20.00" && share("100","USD")=="$8.34",share("100","USD") ?? "none")
        precondition(share("10000","JPY")=="\u{a5}834",share("10000","JPY") ?? "none")
        precondition(share("0","USD")==nil)

        let faults:[AccessIssue]=[.interrupted,.conflict,.unavailable,.verification,.missing,.pending,.delivery,.disabled,.unreachable,
                                  .offline,.notAllowed,.notSold,.billing,.restoring,.restoreClosed,.refused(7),.closed,.ended]
        // Only these four always come before Apple's payment sheet. All others may follow it, and Apple can sell a plan after its sheet has
        // closed: they never say that nothing was bought or charged. Nor does any, once this person has been to that sheet.
        let before:[AccessIssue]=[.unavailable,.disabled,.unreachable,.billing]
        func denies(_ words:String)->Bool {
            ["nothing was","nothing new was","no purchase","not charged","not bought","didn’t complete"].contains{words.lowercased().contains($0)}
        }
        for fault in faults {
            let open=fault.words(paid:false),after=fault.words(paid:true),sent=fault.words(paid:false,sent:true)
            precondition(denies(open)==before.contains(fault),open)
            precondition(!denies(sent) && open.hasPrefix(sent) && (sent==open)==(!before.contains(fault)),sent)
            precondition(fault.words(paid:true,sent:true)==after)
            precondition(open.count<=170 && after.count<=170,open)
            // web/tour/app.js finds two things in the sentence itself: an order Apple took, and a payment Apple still tries to take.
            for words in [open,sent] {
                precondition(words.contains("Restore purchases")==[.verification,.delivery].contains(fault),words)
                precondition(words.contains("last payment")==(fault == .billing),words)
            }
            if fault == .pending {
                precondition(after==open && fault.state(paid:false) == .pending && fault.state(paid:true) == .pending)
                precondition(fault.wayOn(paid:false) == .restore)
                continue
            }
            // No plan runs: never "you're subscribed", whatever the phone's own record said before, and Apple's own page is the way on.
            if fault == .ended {
                precondition(after==open && !open.contains("subscribed") && open.contains("no running"),open)
                precondition(fault.wayOn(paid:true) == .manage && fault.state(paid:true) == .failed && fault.state(paid:false) == .failed)
                continue
            }
            // Paid: never again a word that sends somebody back to buying, and always the way to the board.
            let unpaid:PurchaseState=fault == .closed ? .cancelled:.failed
            precondition(fault.state(paid:true) == .failed && fault.state(paid:false)==unpaid,open)
            precondition(after.hasPrefix("You’re subscribed") && after.contains("never charges you"),after)
            precondition(!after.contains("Nothing was bought") && [.board,.close].contains(fault.wayOn(paid:true)),after)
        }
        precondition(AccessIssue.refused(7).words(paid:false).contains("(code 7)"))
        // The page's own sentence, letter for letter. Also true for somebody who closed the sheet on purpose, and both ways on are named.
        precondition(AccessIssue.closed.words(paid:false)=="Apple hasn’t confirmed a payment. You can try again, or tap Restore if you already paid.")
        // A page that asks while the app is busy hears what is going on, and nothing once that is over.
        for stage in [PurchaseState.checking,.confirm,.opening] {precondition(PurchaseState.now(busy:true,stage:stage)==stage)}
        precondition(PurchaseState.now(busy:true,stage:nil) == .checking)
        for stage in [nil,PurchaseState.confirm] {precondition(PurchaseState.now(busy:false,stage:stage)==nil)}
        // A plan still on its way: nobody else has signed in, so it opens the board. A Whop session ends it.
        precondition(PurchaseState.stillExpected(session:nil) && PurchaseState.stillExpected(session:"apple.x.y"))
        for whop in ["user_1.x.y","apple","","whop.apple.x"] {precondition(!PurchaseState.stillExpected(session:whop))}
        precondition(AccessIssue.closed.wayOn(paid:false) == .again)
        precondition(AccessIssue.restoreClosed.wayOn(paid:false) == .restore)
        precondition(!AccessIssue.restoreClosed.words(paid:false).contains("payment"))
        precondition(AccessIssue.ended.wayOn(paid:false) == .manage && AccessIssue.billing.wayOn(paid:false) == .manage && AccessIssue.unavailable.wayOn(paid:false) == .reload)
        precondition(AccessIssue.conflict.wayOn(paid:false) == .close && AccessIssue.unreachable.wayOn(paid:false) == .again)

        // The real scripts, run: only our own pages learn about the direct purchase, and only a page that listens is told.
        func flagged(_ origin:String,frame:Bool=false)->Bool {
            let page=JSContext()!
            page.evaluateScript("var window={}; window.top=\(frame ? "{}":"window"); var location={origin:'\(origin)'};")
            page.evaluateScript(PurchasePage.flag)
            precondition(page.exception==nil)
            precondition(page.evaluateScript("window.pgPurchaseAck===window.pgDirect").toBool())
            return page.evaluateScript("window.pgDirect===1").toBool()
        }
        for host in ["propsgrader.com","www.propsgrader.com","cs2-scout.onrender.com"] {
            precondition(flagged("https://"+host) && !flagged("http://"+host) && !flagged("https://"+host+":444") && !flagged("https://"+host,frame:true))
        }
        for other in ["https://whop.com","https://propsgrader.com.example.com","http://127.0.0.1:8764","null"] {precondition(!flagged(other))}
        let page=JSContext()!
        page.evaluateScript("var window={}; var heard=null; var tell=function(state,text,attempt){"+PurchasePage.tell+"};")
        precondition(page.evaluateScript("tell('checking','')===null").toBool() && page.exception==nil)
        page.evaluateScript("window.pgPurchase=function(){return false};")
        precondition(page.evaluateScript("tell('checking','')===false && tell('confirm','')===false").toBool())
        page.evaluateScript("window.pgPurchase=function(m){return m.attempt==='tour-2'};")
        precondition(page.evaluateScript("!tell('confirm','','tour-1') && tell('confirm','','tour-2')").toBool())
        page.evaluateScript("window.pgPurchase=function(m){heard=JSON.stringify(m)};")
        precondition(page.evaluateScript("tell('failed','It\\'s \\\"so\\\"')").toBool())
        precondition(page.evaluateScript("heard").toString()=="{\"state\":\"failed\",\"text\":\"It's \\\"so\\\"\"}")
    }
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
        let boardURL=Site.board()
        func delay(_ code:Int=503,_ attempt:Int=0,_ hint:String?=nil,
                   url:URL=Site.board(),response:URL?=Site.memberRoot,method:String?="GET")->Double? {
            Site.readDelay(url,response:response,method:method,status:code,attempt:attempt,retryAfter:hint)
        }
        precondition(Site.recoverableRoot(boardURL))
        precondition(delay(502)==1 && delay(503,1)==3 && delay(504,2)==7)
        precondition(delay(url:Site.publicRoot,response:Site.publicRoot)==1)
        precondition(delay(503,3)==9 && delay(502,4)==10)
        precondition((0..<5).compactMap{delay(503,$0)}.reduce(0,+)==30)
        precondition(delay(503,5)==nil && delay(503,-1)==nil)
        precondition(delay(503,1," 6 ")==6 && delay(502,2,"1")==7)
        for hint in ["-1","1.5","NaN","Thu, 01 Jan 2099 00:00:00 GMT","13",""] {
            precondition(delay(503,0,hint)==nil)
        }
        for code in [200,301,401,403,404,429,500] {precondition(delay(code)==nil)}
        for method in ["POST","PUT","DELETE",nil] {precondition(delay(method:method)==nil)}
        for text in ["auth/logout","auth/login","auth/callback","api/apple/purchase","?code=one","checkout"] {
            let url=URL(string:text,relativeTo:Site.memberRoot)!.absoluteURL
            precondition(delay(url:url)==nil && delay(response:url)==nil)
        }
        precondition(delay(response:nil)==nil && delay(response:Site.publicRoot)==nil)
        precondition(delay(url:URL(string:"https://example.com/")!)==nil)
        precondition(!Site.showsBack(Site.login(for:"board")))
        precondition(Site.purchaseRoot(environment:"Production")==Site.memberRoot)
        precondition(Site.purchaseRoot(environment:"Sandbox")==Site.memberRoot)
        for unknown in ["","Xcode","staging","sandbox","Production/"] {
            precondition(Site.purchaseRoot(environment:unknown)==nil)
        }
        // The receipt's name picks the question for the server. Without one the purchase goes on all the same.
        precondition(Site.storeName(receipt:"sandboxReceipt")=="Sandbox")
        precondition(Site.storeName(receipt:"receipt")=="Production" && Site.storeName(receipt:nil)=="Production")
        precondition(!Site.firstParty(URL(string:"https://sandbox.propsgrader.com/")!))
        let intent="/#/board?welcome=1&sports=nba,nfl&apps=underdog,prizepicks&focus=form"
        precondition(Site.purchasedBoard(intent).absoluteString=="https://cs2-scout.onrender.com"+intent)
        for invalid in ["https://example.com/", "/auth/callback", "//example.org", intent+"&redirect=x", intent+"\n", "/#/board?welcome=1&sports=&apps=&focus=%2f"]{
            precondition(Site.purchasedBoard(invalid)==Site.board())
        }
        precondition(Site.board("slips").fragment=="/slips?tab=build")
        purchases()
        var feedback=FeedbackGate()
        precondition(PhoneFeedback(rawValue:"select") == .select && PhoneFeedback(rawValue:"success") == .success)
        precondition(PhoneFeedback(rawValue:"gesture")==nil && PhoneFeedback(rawValue:"pending")==nil)
        precondition(feedback.allow(.select,at:1))
        precondition(!feedback.allow(.light,at:1.015))
        precondition(feedback.allow(.success,at:1.060)) // Result of the same press, delayed by the board
        precondition(!feedback.allow(.error,at:1.064))
        for i in 2...7 {precondition(feedback.allow(.light,at:1.0+Double(i)*0.1))}
        precondition(!feedback.allow(.medium,at:1.9))
        precondition(feedback.allow(.select,at:2.01))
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
        let grid=Split.bounds([-1.2,10.6],target:5,current:5)
        precondition(grid == (-1.5...11.0))
        precondition(Split.bounds([-1.2,10.6],target:5,current:11)==grid)
        precondition(Split.bounds([],target:0,current:12.5)==(-5.0...12.5))
        precondition(Split.bounds([10000],target:9999,current:10000)==(9994.0...10000.0))
        precondition(Split.bounds([-10000],target:-9998,current:-10000)==(-10000.0 ... -9993.0))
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
        // The page of a tapped notification: only a place of ours, always on the member's address.
        let root=Site.memberRoot.absoluteString
        for (path,page) in ["/?#/picks":"#/picks","/#/board?sport=nba":"#/board?sport=nba","/":"#/board","/?#":"#/board","/reviews#write":"reviews#write",
                            "/?#scout/board?sport=nba&open=nba%7Cprizepicks%7C81":"#scout/board?sport=nba&open=nba%7Cprizepicks%7C81",
                            "/#scout/board?open=nba|prizepicks|81":"#scout/board?open=nba%7Cprizepicks%7C81"] {
            precondition(Site.notice(path)?.absoluteString==root+page,"notice \(path)")
        }
        precondition(Site.notice("/?"+study.link!.query!)==study.link!)
        for wrong in ["","picks","//example.com/#/picks","/\\example.com","https://example.com/","https://propsgrader.com/#/picks","javascript:alert(1)","/auth/logout",
                      "/auth/login?next=/","/api/upgrade/me","/#/picks?token=a","/#/a b","/#/%zz","/#/a#b","/#/<b>","/?x=1#/picks","/#/"+String(repeating:"a",count:600)] {
            precondition(Site.notice(wrong)==nil,"notice \(wrong)")
        }
        func profile(_ name:String)->Data {Data("\u{1}x<key>Entitlements</key><dict><key>aps-environment</key>\n\t\t<string>\(name)</string><key>development</key>".utf8)}
        precondition(Site.pushService(profile:nil)=="production" && Site.pushService(profile:Data([0xff,0xfe]))=="production")
        precondition(Site.pushService(profile:profile("development"))=="sandbox" && Site.pushService(profile:profile("production"))=="production")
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
