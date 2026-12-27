import Foundation

// One product, one live front end. Keep every route and its query on the first-party site.
enum Site {
    static let publicRoot = URL(string:"https://propsgrader.com/")!
    static let memberRoot = URL(string:"https://cs2-scout.onrender.com/")!
    static let hosts=Set(["propsgrader.com","www.propsgrader.com","cs2-scout.onrender.com"])
    // Both of Apple's stores are answered by the one member server. App Review and TestFlight buy in
    // Sandbox. The purchase record names its store; the server checks that record.
    static func purchaseRoot(environment:String)->URL? {
        environment=="Production" || environment=="Sandbox" ? memberRoot:nil
    }
    // Which store this copy came from only picks the question the server is asked before Apple's sheet. Access is
    // decided later, by the purchase record Apple signed. So the receipt's file name is enough, and Apple is not
    // asked about the app itself right before a purchase: AppTransaction fails for somebody who is not signed in.
    static func storeName(receipt:String?)->String {receipt=="sandboxReceipt" ? "Sandbox":"Production"}
    static func memberHost(_ host:String?)->Bool {host==callbackHost}
    static let shortcuts = ["board":"/board","slips":"/slips?tab=build","edge":"/ev","picks":"/picks"]
    static func https(_ u:URL) -> Bool {
        u.scheme?.lowercased()=="https" && u.user==nil && u.password==nil && (u.port==nil || u.port==443) && u.host != nil
    }
    static func firstParty(_ u:URL?) -> Bool {
        guard let u else{return false}
        return https(u) && hosts.contains(u.host?.lowercased() ?? "")
    }
    /// Only the app's own page reads may recover during a short deploy. The
    /// fragment identifies the board route and does not travel over HTTP.
    static func recoverableRoot(_ url:URL) -> Bool {
        firstParty(url) && url.path=="/" && url.query==nil
            && (url.host==publicRoot.host || url.host==memberRoot.host)
    }
    static func readDelay(_ url:URL,response:URL?,method:String?,status:Int,attempt:Int,retryAfter:String?) -> Double? {
        // The persistent disk can take over 20 seconds to move on deploy.
        // Spread five bounded reads over 30 seconds before manual recovery.
        let seconds=[1.0,3.0,7.0,9.0,10.0]
        guard seconds.indices.contains(attempt),method=="GET",
              [502,503,504].contains(status),recoverableRoot(url),
              let response,recoverableRoot(response),response.host==url.host else{return nil}
        let delay=seconds[attempt]
        guard let retryAfter else{return delay}
        let text=retryAfter.trimmingCharacters(in:.whitespacesAndNewlines)
        // Never shorten a requested delay. Let the member retry manually if
        // the server gives an unknown form or a longer wait.
        guard !text.isEmpty,text.utf8.allSatisfy({(48...57).contains($0)}),
              let wait=Int(text),wait<=12 else{return nil}
        return max(delay,Double(wait))
    }
    static func showsBack(_ u:URL) -> Bool {
        if !firstParty(u) {return false}
        let classic=URLComponents(url:u,resolvingAgainstBaseURL:false)?.queryItems?.contains(where:{$0.name=="view" && $0.value=="classic"}) ?? false
        return classic || (!u.path.isEmpty && u.path != "/" && !u.path.hasPrefix("/auth/"))
    }
    static func board(_ route:String="board") -> URL {
        var parts=URLComponents(url:memberRoot,resolvingAgainstBaseURL:false)!
        parts.fragment=shortcuts[route] ?? shortcuts["board"]
        return parts.url!
    }
    // Allow only a local board fragment from the onboarding page, never a host or callback.
    static func purchasedBoard(_ intent:String?) -> URL {
        guard let intent, intent.utf8.count < 600,
              intent.range(of:#"\A/#/board\?welcome=1&sports=[a-z0-9,]*&apps=[a-z0-9_,]*&focus=(board|gaps|form)\z"#,options:.regularExpression) != nil,
              var parts=URLComponents(url:memberRoot,resolvingAgainstBaseURL:false) else{return board()}
        parts.fragment=String(intent.dropFirst(2))
        return parts.url ?? board()
    }
    static func login(for route:String) -> URL {
        var p=URLComponents(url:memberRoot.appendingPathComponent("auth/login"),resolvingAgainstBaseURL:false)!
        p.queryItems=[.init(name:"next",value:"/#"+(shortcuts[route] ?? shortcuts["board"]!))]
        return p.url!
    }
    static let lineKeys=["sport","player","stat","period","book","line"]
    static let callbackPath="/auth/callback"
    static let callbackHost="cs2-scout.onrender.com"
    static func exactItems(_ url:URL) -> [String:String]? {
        guard let items=URLComponents(url:url,resolvingAgainstBaseURL:false)?.queryItems,items.count<=20 else{return nil}
        var map=[String:String]()
        for item in items {
            guard let v=item.value, !v.isEmpty, v.count<=4096, item.name.count<=50, map[item.name]==nil,
                  v.rangeOfCharacter(from:.controlCharacters)==nil else{return nil}
            map[item.name]=v
        }
        return map
    }
    // Accept only an original player-line URL. No extra query, fragment, auth or command parameters.
    static func sharedLine(_ url:URL) -> URL? {
        guard firstParty(url), [publicRoot.host,memberRoot.host].contains(url.host),
              url.path=="/", url.fragment==nil, url.absoluteString.count<=2000,
              var form=URLComponents(url:url,resolvingAgainstBaseURL:false) else{return nil}
        // Browser URLSearchParams encodes a space as + and a literal plus as %2B.
        form.percentEncodedQuery=form.percentEncodedQuery?.replacingOccurrences(of:"+",with:"%20")
        guard let parsed=form.url,let pairs=exactItems(parsed),Set(pairs.keys)==Set(lineKeys),
              let number=pairs["line"].flatMap(Double.init),number.isFinite,abs(number)<=10000 else{return nil}
        return shareURL(lineKeys.compactMap{pairs[$0]})
    }
    /// The page a notification names: a place on the board, the reviews, or one player's line. It always opens on the member's own address.
    /// Anything else is nil, and the tap only brings the app to the front.
    static func notice(_ path:String) -> URL? {
        let path=path.replacingOccurrences(of:"|",with:"%7C")
        guard path.hasPrefix("/"),!path.hasPrefix("//"),path.utf8.count<=600,!path.lowercased().contains("token") else{return nil}
        if path.range(of:#"\A/(reviews)?\??(#([A-Za-z0-9._~!$&'()*+,;=:@/?-]|%[0-9A-Fa-f]{2})*)?\z"#,options:.regularExpression) != nil,
           var parts=URLComponents(url:memberRoot,resolvingAgainstBaseURL:false) {
            if path.hasPrefix("/reviews"){parts.path="/reviews"}
            let place=path.firstIndex(of:"#").map{String(path[path.index(after:$0)...])} ?? ""
            if place.isEmpty{return parts.path=="/" ? board():parts.url}
            parts.percentEncodedFragment=place
            return parts.url
        }
        return URL(string:path,relativeTo:memberRoot).flatMap{sharedLine($0.absoluteURL)}
    }
    /// Which of Apple's two notification services knows this copy. Only a copy signed for development says so in its profile. TestFlight and the
    /// App Store use production.
    static func pushService(profile:Data?) -> String {
        guard let profile,let text=String(data:profile,encoding:.isoLatin1),
              let key=text.range(of:"<key>aps-environment</key>") else{return "production"}
        return text[key.upperBound...].prefix(80).contains("<string>development</string>") ? "sandbox":"production"
    }
    static func shareURL(_ values:[String]) -> URL? {
        guard values.count==lineKeys.count,values.allSatisfy({!$0.isEmpty && $0.count<=120 && $0.rangeOfCharacter(from:.controlCharacters)==nil}) else{return nil}
        let safe=CharacterSet(charactersIn:"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
        var c=URLComponents(url:memberRoot,resolvingAgainstBaseURL:false)!
        var parts=[String]()
        for (key,value) in zip(lineKeys,values) {
            guard let v=value.addingPercentEncoding(withAllowedCharacters:safe) else{return nil}
            parts.append(key+"="+v)
        }
        c.percentEncodedQuery=parts.joined(separator:"&")
        return c.url
    }
    static func signInTarget(_ u:URL, for page:URL?) -> URL {
        // Only 'next' goes to the known login origin. The server owns the return allowlist.
        var dst=URLComponents(url:memberRoot.appendingPathComponent("auth/login"),resolvingAgainstBaseURL:false)!
        var next=exactItems(u)?["next"]
        if next==nil,let page,let line=sharedLine(page),let params=line.query {
            next="/?"+params
        } else if next==nil,let page,firstParty(page),["/reviews","/record","/sports","/lol"].contains(page.path){
            next=page.path+(page.fragment.map{"#"+$0} ?? "")
        }
        next = next ?? "/#/board"
        if let next,next.count<=600,
           let path=next.split(maxSplits:1,omittingEmptySubsequences:false,whereSeparator:{$0=="?" || $0=="#"}).first,
           ["/","/sports","/sports/","/lol","/reviews","/record","reviews"].contains(String(path)),
           !next.contains("\\"),!next.lowercased().contains("token"),!next.contains("@"),!next.contains("://") {
            dst.queryItems=[URLQueryItem(name:"next",value:next)]
            dst.percentEncodedQuery=dst.percentEncodedQuery?.replacingOccurrences(of:"+",with:"%2B")
        }
        if dst.queryItems==nil{return login(for:"board")}
        return dst.url!
    }
    static func loginState(_ u:URL) -> String? {
        guard https(u),u.host=="api.whop.com",u.path=="/oauth/authorize",u.fragment==nil,
              let q=exactItems(u),q["client_id"] != nil,q["response_type"]=="code",
              q["code_challenge_method"]=="S256",q["code_challenge"]?.count==43,
              q["redirect_uri"]=="https://"+callbackHost+callbackPath,
              let state=q["state"],(16...256).contains(state.count) else{return nil}
        return state
    }
    static func completion(_ u:URL, expected:String) -> URL? {
        guard https(u),u.host==callbackHost,u.path==callbackPath,u.fragment==nil,
              let q=exactItems(u),q["state"]==expected,let code=q["code"],q["error"]==nil else{return nil}
        var c=URLComponents(url:memberRoot.appendingPathComponent("auth/callback"),resolvingAgainstBaseURL:false)!
        c.queryItems=[URLQueryItem(name:"code",value:code),URLQueryItem(name:"state",value:expected)]
        c.percentEncodedQuery=c.percentEncodedQuery?.replacingOccurrences(of:"+",with:"%2B")
        return c.url
    }
    static func testOrigin(_ u:URL?) -> Bool {
#if DEBUG && targetEnvironment(simulator)
        return u?.scheme=="http" && u?.host=="127.0.0.1" && u?.port==8764
#else
        return false
#endif
    }
}

// The installed board and tour both use this vocabulary. Feedback has no
// connection to the user gesture needed for sign-in, purchases or links.
enum PhoneFeedback:String {
    case select,light,medium,success,error
    static let mutedKey="pg.phone.feedback.muted"
}
struct FeedbackGate {
    private var recent:[TimeInterval]=[]
    mutating func allow(_ kind:PhoneFeedback,at time:TimeInterval)->Bool {
        recent.removeAll { time<$0 || time-$0>=1 }
        let answer=kind == .success || kind == .error
        guard recent.count<8, recent.last.map({time-$0 >= (answer ? 0.045:0.075)}) ?? true else{return false}
        recent.append(time)
        return true
    }
}

struct Sample:Decodable,Hashable {
    let label:String
    let value:Double
}
struct Study:Decodable,Identifiable {
    let id=UUID()
    var title:String
    var subtitle:String
    var target:Double
    var samples:[Sample]
    var sport:String?
    var player:String?
    var stat:String?
    var period:String?
    var book:String?
    var historyNote:String?
    enum CodingKeys:String,CodingKey {case title,subtitle,target,samples,sport,player,stat,period,book,historyNote}
    static var empty:Study { Study(title:"Line Lab",subtitle:"On this iPhone",target:0,samples:[]) }
    static func decode(_ value:Any)->Study? {
        guard let raw=value as? [String:Any], let rows=raw["samples"] as? [Any], rows.count<=50,
              JSONSerialization.isValidJSONObject(raw),
              let data=try? JSONSerialization.data(withJSONObject:raw),data.count<=22000,
              let input=try? JSONDecoder().decode(Study.self,from:data),
              !input.title.isEmpty,input.title.count<=120,input.subtitle.count<=180,(input.historyNote?.count ?? 0)<=220,
              input.target.isFinite,abs(input.target)<=10000,
              input.samples.allSatisfy({$0.value.isFinite && abs($0.value)<=10000 && $0.label.count<=130})
              else{return nil}
        return input
    }
    var link:URL? {
        guard let sport,let player,let stat,let period,let book else{return nil}
        guard target.isFinite,abs(target)<=10000 else{return nil}
        let value=target.rounded()==target ? String(Int(target)):String(target)
        return Site.shareURL([sport,player,stat,period,book,value])
    }
}

struct Split: Equatable {
    let above,below,ties:Int
    let average,median:Double
    init?(_ values:[Double],line:Double) {
        guard (1...50).contains(values.count), values.allSatisfy({$0.isFinite && abs($0)<=10000}),line.isFinite else{return nil}
        let s=values.sorted(), n=s.count
        above=s.filter{$0>line}.count
        below=s.filter{$0<line}.count
        ties=n-above-below
        average=s.reduce(0,+)/Double(n)
        median=(s[(n-1)/2]+s[n/2])/2
    }
    /// Keep every drag on the same half-point grid. A fractional result must
    /// not shift the thumb's ticks, nor may a drag move its own end stops.
    static func bounds(_ values:[Double],target:Double,current:Double)->ClosedRange<Double> {
        let low=min(target-5,values.min() ?? 0,current)
        let high=max(target+5,values.max() ?? 5,current)
        return max(-10000,floor(low*2)/2)...min(10000,ceil(high*2)/2)
    }
    static func windows(_ n:Int)->[Int] {
        n>0 ? [5,10,20].filter{$0<n}+[n] : []
    }
    static func numbers(_ text:String)->[Double]? {
        let fields=text.split(whereSeparator:{$0.isWhitespace || $0=="," || $0==";"})
        let values=fields.compactMap{Double($0)}
        guard fields.count==values.count,(1...50).contains(values.count),
            values.allSatisfy({$0.isFinite && abs($0)<=10000}) else{return nil}
        return values
    }
}
extension Double {
    var label:String {formatted(.number.precision(.fractionLength(0...2)))}
}

struct SiteDialog:Identifiable {
    let id=UUID()
    let message:String
    let accept:()->Void
    let decline:(()->Void)?
    // Dismissing the browser and responding to an alert can coincide. Complete WebKit only once.
    init(message:String,accept:@escaping ()->Void,decline:(()->Void)?) {
        self.message=message
        var finished=false
        self.accept={guard !finished else{return}; finished=true;accept()}
        if let decline {
            self.decline={guard !finished else{return}; finished=true;decline()}
        } else {self.decline=nil}
    }
    func cancel(){(decline ?? accept)()}
}
