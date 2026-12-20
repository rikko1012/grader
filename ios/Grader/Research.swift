import Foundation

// One product, one live front end. Keep every route and its query on the first-party site.
enum Site {
    static let publicRoot = URL(string:"https://propsgrader.com/")!
    static let memberRoot = URL(string:"https://cs2-scout.onrender.com/")!
    static let hosts:Set<String> = ["propsgrader.com","www.propsgrader.com","cs2-scout.onrender.com"]
    static let shortcuts = ["board":"/board?sport=all","slips":"/slips?tab=build","edge":"/ev","picks":"/picks"]
    static func https(_ u:URL) -> Bool {
        u.scheme?.lowercased()=="https" && u.user==nil && u.password==nil && (u.port==nil || u.port==443) && u.host != nil
    }
    static func firstParty(_ u:URL?) -> Bool {
        guard let u else{return false}
        return https(u) && hosts.contains(u.host?.lowercased() ?? "")
    }
    static func showsBack(_ u:URL) -> Bool {
        if !firstParty(u) {return false}
        let classic=URLComponents(url:u,resolvingAgainstBaseURL:false)?.queryItems?.contains(where:{$0.name=="view" && $0.value=="classic"}) ?? false
        return classic || (!u.path.isEmpty && u.path != "/" && !u.path.hasPrefix("/auth/"))
    }
    static func provider(_ u:URL) -> Bool {
        let host=u.host?.lowercased() ?? ""
        return https(u) && (host=="whop.com" || host.hasSuffix(".whop.com"))
    }
    static func board(_ route:String="board") -> URL {
        var parts=URLComponents(url:memberRoot,resolvingAgainstBaseURL:false)!
        parts.fragment=shortcuts[route] ?? shortcuts["board"]
        return parts.url!
    }
    static func login(for route:String) -> URL {
        var p=URLComponents(url:publicRoot.appendingPathComponent("auth/login"),resolvingAgainstBaseURL:false)!
        p.queryItems=[.init(name:"next",value:"/#"+(shortcuts[route] ?? shortcuts["board"]!))]
        return p.url!
    }
    static func testOrigin(_ u:URL?) -> Bool {
#if DEBUG && targetEnvironment(simulator)
        return u?.scheme=="http" && u?.host=="127.0.0.1" && u?.port==8764
#else
        return false
#endif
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
    enum CodingKeys:String,CodingKey {case title,subtitle,target,samples,sport,player,stat,period,book}
    static var empty:Study { Study(title:"Line Lab",subtitle:"On this iPhone",target:0,samples:[]) }
    static func decode(_ value:Any)->Study? {
        guard let raw=value as? [String:Any], let rows=raw["samples"] as? [Any], rows.count<=50,
              JSONSerialization.isValidJSONObject(raw),
              let data=try? JSONSerialization.data(withJSONObject:raw),data.count<=22000,
              let input=try? JSONDecoder().decode(Study.self,from:data),
              !input.title.isEmpty,input.title.count<=120,input.subtitle.count<=180,
              input.target.isFinite,abs(input.target)<=10000,
              input.samples.allSatisfy({$0.value.isFinite && abs($0.value)<=10000 && $0.label.count<=130})
              else{return nil}
        return input
    }
    var link:URL? {
        guard let sport,let player,let stat,let period,let book else{return nil}
        let keys=["sport","player","stat","period","book","line"]
        let vals=[sport,player,stat,period,book,String(target)]
        guard vals.allSatisfy({!$0.isEmpty && $0.count<=120 && $0.rangeOfCharacter(from:.controlCharacters)==nil}) else{return nil}
        var c=URLComponents(url:Site.publicRoot,resolvingAgainstBaseURL:false)!
        c.queryItems=zip(keys,vals).map{URLQueryItem(name:$0.0,value:$0.1)}
        c.percentEncodedQuery=c.percentEncodedQuery?.replacingOccurrences(of:"+",with:"%2B")
        return c.url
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
