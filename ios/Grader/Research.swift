import Foundation

enum Sport {
    static let all = ["nba","nfl","soccer","tennis","nhl","cbb","cfb","mlb","wnba","cs2","lol","dota","valorant","cod"]
    static let demo = ["nfl","nba","cs2"]
    static func title(_ key:String) -> String {
        ["lol":"LoL","dota":"Dota 2","soccer":"Soccer","tennis":"Tennis","valorant":"Valorant","cod":"CoD"][key] ?? key.uppercased()
    }
}
extension Double {
    var statText:String { formatted(.number.precision(.fractionLength(0...2))) }
    var oddsText:String { formatted(.percent.precision(.fractionLength(1))) }
}
struct ResultPoint: Codable,Hashable {
    let label:String
    let value:Double
}
struct RecordCount: Codable,Hashable {
    var over:Int?
    var under:Int?
    var push:Int?
    let n:Int
    func hit(_ side:String?) ->Int? { side=="over" ? over : side=="under" ? under : nil }
    var valid:Bool {
        let parts = [over,under,push].compactMap{$0}
        guard n>0,n<100000, !parts.isEmpty, parts.allSatisfy({$0 >= 0 && $0 <= n}) else{return false}
        return parts.reduce(0,+) <= n
    }
}
struct Split:Equatable {
    let above:Int
    let below:Int
    let ties:Int
    let average:Double
    let median:Double
    let total:Int
    init?(_ v:[Double],line:Double) {
        guard !v.isEmpty, v.allSatisfy({$0.isFinite}), line.isFinite else {return nil}
        let s=v.sorted(), n=s.count
        total=n
        above=s.filter{$0>line}.count
        below=s.filter{$0<line}.count
        ties=n-above-below
        average=s.reduce(0,+)/Double(n)
        median=(s[(n-1)/2]+s[n/2])/2
    }
    static func windows(_ count:Int) ->[Int] {
        guard count>0 else{return []}
        return ([5,10,20].filter{$0<count}+[count])
    }
    static func slice(_ points:[ResultPoint],window:Int) ->[ResultPoint] {
        Array(points.suffix(windows(points.count).contains(window) ? window:points.count))
    }
    static func numbers(_ text:String)-> [Double]? {
        let parts=text.split(whereSeparator:{$0.isWhitespace || $0=="," || $0==";"})
        guard (1...50).contains(parts.count) else{return nil}
        let values=parts.compactMap{Double($0)}
        guard values.count==parts.count, values.allSatisfy({$0.isFinite && abs($0)<=10000}) else{return nil}
        return values
    }
}
struct ResearchLine:Identifiable,Codable,Hashable {
    let id:String
    let playerID:String
    let sport:String
    let event:String
    let eventName:String
    let name:String
    let role:String
    let stat:String
    let period:String
    let book:String
    let line:Double
    let grade:String?
    let chance:Double?
    let side:String?
    let projection:Double?
    let isExample:Bool
    var archiveDate:String?=nil
    var history:[String:RecordCount]=[:]
    var games:[ResultPoint]=[]
    var opening:Double?=nil
    var push:Double?=nil
    var note:String?=nil
    var seen:Date?=nil
    var start:Date?=nil
    var platform:String?=nil
    var rowID:String?=nil
    var marketID:String?=nil
    var revision:String?=nil
    var locks:Date?=nil
    // A cached response or a late lock must never keep a started event open.
    var expiresAt:Date {
        guard !isExample else {return .distantFuture}
        guard let start, let seen else {return .distantPast}
        return min(start,locks ?? start,seen.addingTimeInterval(3600))
    }
    var playerKey:String {"\(isExample ? "archive":"live")|\(sport)|\(playerID)"}
    var family:[String] {[playerKey,event,marketID ?? stat,period]}
    var sideTitle:String {side?.capitalized ?? "Line"}
    var sub:String {role.isEmpty ? Sport.title(sport) : role}
    var titleGrade:String {grade ?? (chance == nil ? "Line" : "Estimate")}
    static func bundled() -> [ResearchLine] {
        guard let url=Bundle.main.url(forResource:"Examples",withExtension:"json"),let data=try? Data(contentsOf:url) else{return []}
        return (try? JSONDecoder().decode([ResearchLine].self,from:data)) ?? []
    }
}

typealias JObject=[String:Any]
enum DataIssue:Error,LocalizedError {
    case unavailable, signIn, expired, busy, moved, invalid, noHistory, offline
    var errorDescription:String? {
        switch self {
        case .signIn: return "Sign in with an existing membership to see current lines."
        case .expired: return "Your session has ended. Sign in again to refresh the board."
        case .busy: return "This sport is refreshing. Try again shortly."
        case .moved: return "The offer changed. Return to the board and refresh."
        case .invalid: return "The board returned incomplete data. Pull to refresh."
        case .noHistory: return "Individual results are unavailable for this line."
        case .offline: return "Check your connection or explore saved examples."
        case .unavailable: return "This sport is unavailable right now. Try another sport."
        }
    }
}
private func obj(_ v:Any?)->JObject {v as? JObject ?? [:]}
private func num(_ v:Any?)->Double? {
    if let x=v as? NSNumber, String(cString:x.objCType) != "c", x.doubleValue.isFinite{return x.doubleValue}
    return nil
}
private func text(_ v:Any?)->String? {
    if let s=v as? String, !s.isEmpty{return s}
    if let x=num(v),abs(x)<9.0e15{return String(Int(x))}
    return nil
}
private func prob(_ v:Any?)->Double? {guard let p=num(v), (0...1).contains(p) else{return nil};return p}
private func timestamp(_ v:Any?)->Date? {
    if let d=num(v){return Date(timeIntervalSince1970:d>1e12 ? d/1000:d)}
    guard let s=text(v) else{return nil}
    if let d=try? Date(s,strategy:.iso8601){return d}
    return try? Date(s,strategy:.iso8601.time(includingFractionalSeconds:true))
}
enum SavedPlayers {
    static func scoped(_ previous:Set<String>,previousSession:String?,activeSession:String?) -> Set<String> {
        guard let activeSession, !activeSession.isEmpty, previousSession == activeSession else {
            return previous.filter{$0.hasPrefix("archive|")}
        }
        return previous
    }
}
struct ResearchBatch {
    var lines:[ResearchLine]=[]
    var skipped=0
    var original=0
    static func read(_ data:Data, sport:String, now:Date=Date())throws -> ResearchBatch {
        let doc=obj(try JSONSerialization.jsonObject(with:data))
        guard (text(doc["sport"]) ?? sport)==sport, let records=doc["records"] as? [Any] else{throw DataIssue.invalid}
        var batch=ResearchBatch(),seenIDs=Set<String>()
        batch.original=records.count
        let feeds=obj(doc["feeds"])
        for raw in records {
            let d=obj(raw)
            guard let record=parse(d,sport:sport,now:now,feeds:feeds),seenIDs.insert(record.id).inserted else{batch.skipped+=1;continue}
            batch.lines.append(record)
        }
        return batch
    }
    static func parse(_ d:JObject, sport:String, now:Date, feeds:JObject=[:]) ->ResearchLine? {
        let event=obj(d["event"]), player=obj(d["player"]), m=obj(d["market"]), o=obj(d["offer"]), sc=obj(d["scout"]), state=obj(d["state"])
        guard text(d["sport"])==sport, let who=text(player["name"]),let playerKey=text(player["key"]),
            let eventID=text(event["id"]),let stat=text(m["stat_label"]) ?? text(m["stat"]),let period=text(m["period_label"]) ?? text(m["period"]),
            let book=text(o["platform"]),let oid=text(o["offer_id"]),let line=num(o["line"]),abs(line)<=10000,
            text(m["line_type"])=="standard",["ok","ready","fresh","live"].contains(text(state["kind"]) ?? ""),
            d["inventory_only"] as? Bool != true,
            text(event["status"])=="scheduled",let start=timestamp(event["start_utc"]),start>now,
            (timestamp(event["lock_utc"]) ?? start)>now else {return nil}
        let feed=obj(feeds[book])
        guard (text(feed["state"]) ?? "ok")=="ok" else{return nil}
        let lower=obj(o["under"])["offered"] as? Bool==true, higher=obj(o["over"])["offered"] as? Bool==true
        guard lower || higher else{return nil}
        guard let observed=timestamp(o["seen_at"]) ?? timestamp(feed["at"]),
                now.timeIntervalSince(observed)<3600,observed.timeIntervalSince(now)<=300 else{return nil}
        let s=text(sc["side"]),held=obj(sc["hold"])
        let invalidSide=(s=="under" && !lower) || (s=="over" && !higher) || (s != "over" && s != "under")
        let pending=d["forecast_pending"] as? Bool==true
        let holdText=text(held["short"]) ?? text(held["reason"]) ?? text(held["label"]) ?? text(sc["hold"])
        let hasHold=holdText != nil || !held.isEmpty || sc["hold"] as? Bool==true
        let withheld=hasHold || pending || (sc["chance_withheld"] as? Bool==true) || (obj(sc["offer_fact"])["actionable"] as? Bool==false) || invalidSide
        let shown=obj(sc["shown"])
        let excl=text(shown["basis"])=="excl_push"
        let confirmedBasis = !excl || (prob(shown["p_push"]) ?? 1)<1
        let chance=withheld || !confirmedBasis ? nil : prob((excl ? shown:sc)["p_side"])
        let grade=text(sc["grade"]).map{$0.lowercased()=="lean" ? "Lean":$0}
        let letter=grade.flatMap{["A+","A","A-","B+","B","B-","C+","C","C-","D","Lean"].contains($0) ? $0 : nil}
        let note=holdText ?? (hasHold ? "Held" : pending ? "Forecast pending" : withheld ? "Line only" : nil)
        let safeGrade=chance == nil ? nil:(sc["letter_held"] as? Bool==true ? "Lean":letter)
        var history:[String:RecordCount]=[:]
        for key in ["l5","l10","l20","h2h","szn"] {
            let h=obj(obj(d["history"])[key])
            if let n=h["n"] as? Int {
                let tally=RecordCount(over:h["over"] as? Int,under:h["under"] as? Int,push:h["push"] as? Int,n:n)
                if tally.valid{history[key]=tally}
            }
        }
        let revision=text(o["revision"])
        return ResearchLine(id:[sport,book,oid,eventID,playerKey,text(m["stat"]) ?? stat,period,String(line),revision ?? ""].joined(separator:"|"),
            playerID:playerKey,sport:sport,event:eventID,eventName:text(event["label"]) ?? Sport.title(sport),
            name:who,role:text(player["role"]) ?? "",stat:stat,period:period,book:text(o["platform_label"]) ?? book,
            line:line,grade:safeGrade,chance:chance,side:withheld || !confirmedBasis ? nil:s,projection:pending ? nil:num(sc["projection"]),
            isExample:false,history:history,opening:num(o["moved_from"]),push:excl && chance != nil ? prob(shown["p_push"]):nil,
            note:note,seen:observed,start:start,platform:book,rowID:oid,marketID:text(m["stat"]),revision:revision,locks:timestamp(event["lock_utc"]) ?? start)
    }
    static func results(_ data:Data, matching line:ResearchLine, now:Date=Date()) throws->[ResultPoint] {
        let d=obj(try JSONSerialization.jsonObject(with:data))
        guard let r=parse(obj(d["record"]),sport:line.sport,now:now),r.id==line.id,r.family==line.family else{throw DataIssue.moved}
        let h=obj(d["history"])
        let samples=h["series"] as? [JObject]
        let raw=(samples?.isEmpty == false ? samples:h["hltv_series"] as? [JObject]) ?? []
        guard !raw.isEmpty else {throw DataIssue.noHistory}
        // Server series are newest first. The chart is chronological.
        let points=[JObject](raw.prefix(20)).reversed().compactMap { x -> ResultPoint? in
            guard let value=num(x["value"]), let day=text(x["date"]), abs(value)<=10000 else{return nil}
            return ResultPoint(label:[day,text(x["opponent"])].compactMap{$0}.joined(separator:" · "),value:value)
        }
        guard !points.isEmpty else{throw DataIssue.noHistory}
        return points
    }
}
