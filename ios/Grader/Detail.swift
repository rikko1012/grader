import SwiftUI
import Charts

struct HistoryBars:View {
    let points:[ResultPoint]
    let line:Double
    let side:String?
    @State private var focus:String?
    var fixedWindow=false
    @State private var period=10
    var body:some View{
        let portion=fixedWindow ? points:Split.slice(points,window:period)
        let idx=focus.flatMap{Int($0)}.flatMap{portion.indices.contains($0) ? $0:nil}
        let i=idx ?? max(portion.count-1,0)
        let hi=max(portion.map(\.value).max() ?? 1,line,1)
        let lo=min(portion.map(\.value).min() ?? 0,line,0)
        let pad=(hi-lo)*0.16
        VStack(alignment:.leading,spacing:15){
            HStack{
                Text("Recent results").font(.headline).fixedSize(horizontal:false, vertical:true)
                Spacer(minLength:8)
                if !fixedWindow && points.count>5{
                    Picker("History window",selection:$period){
                        ForEach(Split.windows(points.count),id:\.self){n in Text("L\(n)").tag(n)}
                    }.pickerStyle(.segmented).frame(maxWidth:158)
                }
            }
            if let stats=Split(portion.map(\.value),line:line){
                HStack(spacing:7){
                    Text("\(stats.above) above").foregroundStyle(Ink.sky)
                    Text("· \(stats.below) below").foregroundStyle(Ink.peach)
                    if stats.ties>0{Text("· \(stats.ties) tied")}
                    Spacer()
                    Text("Avg \(stats.average.statText)").foregroundStyle(Ink.secondary)
                }.font(.footnote.weight(.semibold)).monospacedDigit()
                HStack(spacing:8){
                    Rectangle().fill(.clear).frame(width:21,height:1)
                        .overlay{LineKey().stroke(.white,style:StrokeStyle(lineWidth:1.25,dash:[3,2]))}
                    Text("Line \(line.statText)").font(.caption.weight(.semibold))
                    Spacer()
                    Text("\(portion.count) results").captionStyle()
                }
                Chart{
                    ForEach(portion.indices,id:\.self){k in
                        let result=portion[k].value
                        if result == 0 {
                            PointMark(x:.value("Game",String(k)),y:.value("Result",0))
                                .symbolSize(43)
                                .foregroundStyle(result==line ? Ink.secondary:result>line ? Ink.sky:Ink.peach)
                                .accessibilityLabel(Text(portion[k].label))
                                .accessibilityValue("Zero")
                        }else{
                        BarMark(x:.value("Game",String(k)), y:.value("Result",result),width:.ratio(0.72))
                            .foregroundStyle((result==line ? Ink.secondary:result>line ? Ink.sky:Ink.peach).gradient)
                            .cornerRadius(4)
                            .opacity(idx == nil || idx==k ? 1:0.54)
                            .accessibilityLabel(Text(portion[k].label))
                            .accessibilityValue(Text(result.statText))
                        }
                    }
                    RuleMark(y:.value("Line",line))
                        .lineStyle(StrokeStyle(lineWidth:1.2,dash:[4,3]))
                        .foregroundStyle(.white)

                }
                .chartXAxis(.hidden)
                .chartXScale(domain:portion.indices.map { String($0) })
                .chartYAxis{
                    AxisMarks(values:.automatic(desiredCount:4)){
                        AxisGridLine().foregroundStyle(.white.opacity(0.09))
                        AxisValueLabel().foregroundStyle(Ink.secondary)
                    }
                }
                .chartYScale(domain:(lo < 0 ? lo-pad:-pad/3)...(hi+pad/2))
                .chartXSelection(value:$focus)
                .frame(height:153).padding(.top,4)
                HStack {
                    Text(portion[i].label).foregroundStyle(Ink.secondary)
                    Spacer()
                    Text("\(portion[i].value.statText)  •  \(portion[i].value>line ? "Above" : portion[i].value<line ? "Below" : "Tied")").bold()
                }.font(.footnote).monospacedDigit()
                Text("Oldest to newest. Tap a bar for the result. A tie means the result equals the line.").captionStyle()
            }
        }.onChange(of:period){_,_ in focus=nil}
            .onAppear{if points.count<10{period=points.count}}
    }
}
struct LineKey:Shape {
    func path(in rect:CGRect)->Path {
        var p=Path()
        p.move(to:CGPoint(x:rect.minX,y:rect.midY))
        p.addLine(to:CGPoint(x:rect.maxX,y:rect.midY))
        return p
    }
}
struct Detail:View {
    let initialID:String
    let match:[String]
    @State private var selection:String?
    @State private var points=[ResultPoint]()
    @State private var pending=false
    @State private var warning:String?
    @EnvironmentObject var store:MemberStore
    var group:[ResearchLine] { (store.connected ? store.live:store.examples).filter{$0.family==match} }
    var current: ResearchLine? { group.first{$0.id==(selection ?? initialID)} }
    var body: some View {
        ScrollView {
            if let row=current {
                VStack(alignment:.leading,spacing:14){
                    Text(row.isExample ? "ARCHIVE  /  DEC 17, 2026":Sport.title(row.sport).uppercased()+"  /  MEMBER").kicker().foregroundStyle(Ink.sky)
                    HStack(alignment:.center){
                        VStack(alignment:.leading,spacing:6){
                            Text(row.name).font(.largeTitle.bold()).tracking(-1)
                            Text("\(row.eventName)  ·  \(row.period)").foregroundStyle(Ink.secondary).font(.subheadline)
                            if let day=row.start {Text(day.formatted(date:.abbreviated,time:.shortened)).captionStyle()}
                        }
                        Spacer()
                        Button{store.toggle(row)}label:{
                            Image(systemName:store.favorites.contains(row.playerKey) ? "star.fill":"star")
                                .font(.title3.weight(.medium)).foregroundStyle(Ink.peach).frame(width:46,height:46).background(Ink.raised,in:Circle())
                        }.accessibilityLabel(store.favorites.contains(row.playerKey) ? "Remove saved player":"Save player")
                    }
                    VStack(alignment:.leading,spacing:15){
                        HStack {
                            Text(row.stat).font(.headline)
                            Spacer()
                            Text(row.book).font(.subheadline.bold()).foregroundStyle(Ink.sky)
                        }
                        HStack(alignment:.center){
                            VStack(alignment:.leading,spacing:3){
                                Text(row.sideTitle+" "+row.line.statText).font(.system(.title,design:.rounded).bold()).monospacedDigit()
                                if let opening=row.opening{Text("Opened at \(opening.statText)").captionStyle()}
                            }
                            Spacer()
                            ScoreBadge(line:row)
                        }
                        Divider()
                        HStack(alignment:.top,spacing:0){
                            Tile(title:"Line",value:row.line.statText)
                            Tile(title:"Projection",value:row.projection?.statText ?? "—")
                            Tile(title:"Estimate",value:row.chance?.oddsText ?? "—",color:Ink.sky)
                        }
                        if let push=row.push{Text("Estimate excludes pushes. Push estimate \(push.oddsText).").captionStyle()}
                        if let gap=row.projection.map({$0-row.line}){
                            Text("Projection \(abs(gap).statText) \(gap == 0 ? "from" : gap > 0 ? "above":"below") the line").font(.footnote.weight(.medium)).foregroundStyle(Ink.secondary)
                        }
                        if let note=row.note{Text(note).captionStyle()}
                        if let seen=row.seen {Text("Source check \(seen.formatted(date:.omitted,time:.shortened))").captionStyle()}
                    }.panel()
                    if group.count>1{
                        VStack(alignment:.leading,spacing:12){
                            Text("Compare lines").font(.headline)
                            ForEach(group){v in
                                Button{
                                    guard row.id != v.id else{return}
                                    points=[];warning=nil; selection=v.id
                                }label:{
                                    HStack{
                                        Image(systemName:v.id==row.id ? "checkmark.circle.fill":"circle").foregroundStyle(v.id==row.id ? Ink.sky:Ink.secondary)
                                        Text(v.book).font(.subheadline.bold())
                                        Spacer(minLength:2)
                                        Text(v.line.statText).font(.headline)
                                        Text(v.titleGrade).font(.caption.bold()).frame(minWidth:36)
                                    }.monospacedDigit().padding(.horizontal,12).frame(minHeight:49)
                                    .background(v.id==row.id ? Ink.sky.opacity(0.12):Ink.raised.opacity(0.65),in:RoundedRectangle(cornerRadius:12))
                                }.buttonStyle(.plain).accessibilityAddTraits(v.id==row.id ? .isSelected:[])
                            }
                            if row.isExample && row.sport=="nfl" && row.stat=="Receptions" {
                                Text("A five-catch game matches 5.0 exactly and falls below 5.5. The grade belongs to that specific line.").captionStyle()
                            }
                        }.panel()
                    }
                    if !row.games.isEmpty || !points.isEmpty {
                        HistoryBars(points:row.isExample ? row.games:points,line:row.line,side:row.side).id(row.id).panel()
                    }else if pending {ProgressView("Checking results…").frame(maxWidth:.infinity).padding()}
                    if let warning {Text(warning).captionStyle()}
                    if row.side != nil,!row.history.isEmpty && (row.games.isEmpty && points.isEmpty || row.history["h2h"] != nil || row.history["szn"] != nil){
                        VStack(alignment:.leading,spacing:12){
                            Text("History at \(row.line.statText)").font(.headline)
                            ForEach(["l5","l10","l20","h2h","szn"],id:\.self){key in
                                if let c=row.history[key],let h=c.hit(row.side) {
                                    HStack{
                                        Text(["h2h":"Head-to-head","szn":"Season"][key] ?? "Last \(String(key.dropFirst()))").font(.subheadline)
                                        Spacer()
                                        Text("\(h)/\(c.n) \(row.sideTitle)").font(.subheadline.bold()).monospacedDigit()
                                    }
                                    ProgressView(value:Double(h),total:Double(c.n)).tint(row.side=="under" ? Ink.peach:Ink.sky)
                                }
                            }
                        }.panel()
                    }
                    Text("The projection is the model’s estimate of the stat. The percentage estimates the displayed side. Recent results show what happened in past games.").captionStyle()
                    Text("For research only. Outcomes are uncertain.").captionStyle()
                }.padding(.horizontal,18).padding(.bottom,26)
            } else {
                ContentUnavailableView("Line changed",systemImage:"arrow.triangle.2.circlepath",description:Text("Return to the board to see the latest available offers."))
            }
        }.baseScreen().toolbar(.visible,for:.navigationBar).toolbar(.hidden,for:.tabBar)
            .navigationTitle(current.map{Sport.title($0.sport)} ?? "Line").navigationBarTitleDisplayMode(.inline)
            .task(id:current?.id){
                points=[];warning=nil;pending=false
                guard let row=current,!row.isExample else{return}
                pending=true
                do {
                    let values=try await store.history(for:row)
                    guard current?.id==row.id,!Task.isCancelled else{return}
                    points=values
                }catch{
                    guard current?.id==row.id,!Task.isCancelled else{return}
                    warning=(error as? DataIssue)?.errorDescription ?? DataIssue.offline.errorDescription
                }
                pending=false
            }
    }
}
struct Tile:View {
    let title:String
    let value:String
    var color:Color = .white
    var body:some View{
        VStack(alignment:.leading,spacing:5){
            Text(title).captionStyle()
            Text(value).font(.title3.bold()).monospacedDigit().foregroundStyle(color).lineLimit(1).minimumScaleFactor(0.75)
        }.frame(maxWidth:.infinity,alignment:.leading)
    }
}
