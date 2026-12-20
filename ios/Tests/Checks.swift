import Foundation

@main enum Checks {
    static func main() throws {
        let demo=try JSONDecoder().decode([ResearchLine].self,from:Data(contentsOf:URL(fileURLWithPath:"Grader/Examples.json")))
        precondition(demo.count>10 && Set(demo.map(\.id)).count==demo.count)
        precondition(demo.allSatisfy{$0.isExample && $0.platform==nil && $0.rowID==nil})
        let offers=demo.filter{$0.playerID=="nfl-demo-0"}
        precondition(offers.count==2 && offers[0].family==offers[1].family)
        precondition(offers[0].grade=="Lean" && offers[0].line==5 && offers[1].grade=="A" && offers[1].line==5.5)
        let values=offers[0].games.suffix(10).map(\.value)
        precondition(Split(values,line:5)?.ties==2 && Split(values,line:5.5)?.below==8)
        precondition(Split([],line:0)==nil && Split([1,5],line:3)?.median==3)
        precondition(Split.numbers("7 5, 0 -2.5")==[7,5,0,-2.5] && Split.numbers("1 x 2")==nil)
        precondition(Split.numbers("nan")==nil && Split.numbers("inf")==nil && Split.numbers("1500000")==nil)
        precondition(Split.windows(0).isEmpty && Split.windows(9)==[5,9] && Split.windows(20)==[5,10,20])
        precondition(Split.windows(50)==[5,10,20,50])
        let v=offers[0].games
        precondition(Split(Split.slice(v,window:10).map(\.value),line:5.5)?.below==8)
        precondition(Split(Split.slice(v,window:20).map(\.value),line:5.5)?.below==17)
        precondition(Split.slice(Array(v.prefix(8)),window:10).count==8)
        let now=Date(timeIntervalSince1970:1800000000)
        var rec:JObject=["sport":"nba","player":["key":"p","name":"Player"],"event":["id":"match","status":"scheduled","start_utc":1800009000],"market":["stat":"ast","period":"game","line_type":"standard"],"offer":["platform":"demo","offer_id":"a","line":5.0,"over":["offered":true],"under":["offered":true],"seen_at":1799999999],"state":["kind":"ok"],"scout":["p_side":0.53,"grade":"A","side":"over","shown":["basis":"excl_push","p_push":0.12,"p_side":0.602]]]
        func parse()->ResearchLine? {ResearchBatch.parse(rec,sport:"nba",now:now)}
        precondition(parse()?.chance==0.602 && parse()?.push==0.12 && parse()?.grade=="A")
        let original=parse()!
        let saved:Set<String>=["archive|nba|a","live|nba|b"]
        precondition(SavedPlayers.scoped(saved,previousSession:"a",activeSession:"a")==saved)
        precondition(SavedPlayers.scoped(saved,previousSession:"a",activeSession:"b")==["archive|nba|a"])
        precondition(SavedPlayers.scoped(saved,previousSession:nil,activeSession:nil)==["archive|nba|a"])
        precondition(original.expiresAt==now.addingTimeInterval(3599))
        precondition(ResearchBatch.parse(rec,sport:"nba",now:original.expiresAt)==nil)
        var timed=original
        timed.start=now.addingTimeInterval(7)
        timed.locks=now.addingTimeInterval(90)
        precondition(timed.expiresAt==timed.start!)
        timed.locks=now.addingTimeInterval(3)
        precondition(timed.expiresAt==timed.locks!)
        precondition(demo.allSatisfy{$0.expiresAt == .distantFuture})
        let sample=try JSONSerialization.data(withJSONObject:["sport":"nba","records":[rec,rec,[:]]] as JObject)
        let batch=try ResearchBatch.read(sample,sport:"nba",now:now)
        precondition(batch.lines.count==1 && batch.skipped==2)
        precondition(ResearchBatch.parse(rec,sport:"cs2",now:now)==nil)
        precondition(ResearchBatch.parse(rec,sport:"nba",now:now,feeds:["demo":["state":"stale"]])==nil)
        precondition(ResearchBatch.parse(rec,sport:"nba",now:now.addingTimeInterval(7200))==nil)
        let prior=rec
        var o=rec["offer"] as! JObject
        o["seen_at"]=nil
        rec["offer"]=o
        precondition(parse()==nil)
        rec=prior
        rec["scout"]=["side":"under","grade":"LEAN","p_side":0.61]
        precondition(parse()?.grade=="Lean")
        rec["scout"]=["side":"over","grade":"A","p_side":0.59,"letter_held":true]
        precondition(parse()?.grade=="Lean")
        let preHold=rec
        for item:Any in [["reason":"Minutes uncertain"],["short":"Price too old"],true,"Hold"] as [Any] {
            rec["scout"]=["side":"under","grade":"A","hold":item,"p_side":0.99,"projection":2.0]
            let held=parse()!
            precondition(held.note != nil && held.projection==2 && held.side==nil && held.chance==nil && held.grade==nil)
        }
        rec=preHold
        rec["forecast_pending"]=true
        precondition(parse()?.chance==nil && parse()?.grade==nil && parse()?.projection==nil)
        rec=prior
        rec["scout"]=["side":"over","grade":"B","shown":["basis":"excl_push","p_side":0.7,"p_push":1.0]]
        precondition(parse()?.grade==nil && parse()?.chance==nil)
        rec=prior
        rec["scout"]=["side":"over","grade":"A","p_side":0.95,"chance_withheld":true]
        precondition(parse()?.chance==nil && parse()?.grade==nil && parse()?.side==nil)
        rec["scout"]=["side":"under","grade":"A","p_side":0.99,"offer_fact":["actionable":false]]
        precondition(parse()?.chance==nil && parse()?.grade==nil)
        rec["scout"]=["side":"over","grade":"B","p_side":0.6]
        var off=rec["offer"] as! JObject
        off["over"]=["offered":false];rec["offer"]=off
        precondition(parse()?.side==nil && parse()?.chance==nil && parse()?.grade==nil)
        off["line"]=4.5;rec["offer"]=off
        let swapped=try JSONSerialization.data(withJSONObject:["record":rec,"history":["series":[["date":"Feb 2","value":2]]]] as JObject)
        do { _=try ResearchBatch.results(swapped,matching:original,now:now);fatalError("Mismatched line accepted") }catch DataIssue.moved{}
        rec["market"]=["line_type":"demon","period":"game","stat":"ast"]
        precondition(parse()==nil)
        if FileManager.default.fileExists(atPath:"Tests/BoardContract.json") {
            let fixture=try Data(contentsOf:URL(fileURLWithPath:"Tests/BoardContract.json"))
            let time=try Date("2026-11-20T20:49:30Z",strategy:.iso8601)
            let actual=try ResearchBatch.read(fixture,sport:"cs2",now:time)
            precondition(actual.lines.count==6 && actual.skipped==1 && !actual.lines.contains{$0.rowID=="pp:17255719"})
            print("Saved CS2 API contract passed. Six upcoming standard lines. One held row excluded.")
        }
        print("Passed archived parity, threshold ties, safe display, freshness, revisions, exclusion, identity and input checks.")
    }
}
