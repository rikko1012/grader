import SwiftUI

enum Ink {
    static let background = Color(red:0.035,green:0.047,blue:0.070)
    static let surface = Color(red:0.081,green:0.098,blue:0.132)
    static let raised = Color(red:0.134,green:0.155,blue:0.193)
    static let sky = Color(red:0.38,green:0.82,blue:1)
    static let peach = Color(red:1,green:0.715,blue:0.46)
    static let mint = Color(red:0.38,green:0.92,blue:0.72)
    static let secondary = Color(red:0.68,green:0.73,blue:0.80)
}
struct Surface: ViewModifier {
    func body(content:Content)->some View {
        content.padding(16).background(Ink.surface,in:RoundedRectangle(cornerRadius:20,style:.continuous))
        .overlay{RoundedRectangle(cornerRadius:20,style:.continuous).stroke(.white.opacity(0.065))}
    }
}
extension View {
    func panel()->some View{modifier(Surface())}
    func captionStyle()->some View{font(.caption.weight(.medium)).foregroundStyle(Ink.secondary)}
    func kicker()->some View{font(.caption2.weight(.bold)).tracking(1.4)}
    func baseScreen()->some View{frame(maxWidth:.infinity,maxHeight:.infinity).background(Ink.background.ignoresSafeArea())}
}
struct Mark:View {
    var body: some View {
        VStack(spacing:4){
            HStack(spacing:3){Capsule().fill(Ink.sky).frame(width:19,height:6);RoundedRectangle(cornerRadius:3).fill(.white).frame(width:7,height:11)}
            HStack(spacing:0){Capsule().fill(Ink.sky).frame(width:15,height:5);RoundedRectangle(cornerRadius:1).fill(.white).frame(width:3,height:10);Capsule().fill(Ink.secondary.opacity(0.4)).frame(width:11,height:5)}
        }.accessibilityHidden(true)
    }
}
struct ModeBanner:View {
    @EnvironmentObject var member:MemberStore
    let login:()->Void
    var body:some View{
        if member.connected {
            HStack{
                Label("Member board",systemImage:"checkmark.seal.fill").foregroundStyle(Ink.mint)
                Spacer()
                if member.busy{ProgressView()} else if let date=member.lastChecked {Text("Checked \(date,style:.time)").foregroundStyle(Ink.secondary)}
            }.font(.caption.weight(.semibold))
        } else {
            HStack(spacing:10){
                VStack(alignment:.leading,spacing:4){
                    Label("Saved examples",systemImage:"clock.arrow.circlepath").font(.footnote.weight(.semibold))
                    Text("Dec 17, 2026  ·  Names omitted").captionStyle()
                }
                Spacer()
                if member.checking{ProgressView()}else{Button("Sign in",action:login).font(.subheadline.bold()).buttonStyle(.bordered).tint(Ink.sky).controlSize(.large)}
            }
        }
    }
}
struct ScoreBadge:View {
    let line:ResearchLine
    var body:some View{
        let color=line.grade=="Lean" || line.grade==nil ? Ink.secondary : Ink.mint
        Text(line.titleGrade).font(line.titleGrade.count>2 ? .caption.bold():.title3.bold()).lineLimit(1)
            .padding(.horizontal,11).frame(minWidth:38,minHeight:36).background(color.opacity(0.10),in:RoundedRectangle(cornerRadius:11))
            .foregroundStyle(color).overlay{RoundedRectangle(cornerRadius:11).stroke(color.opacity(0.28))}
            .accessibilityLabel("Grade \(line.titleGrade)")
    }
}
struct RowCard: View {
    let line:ResearchLine
    let count:Int
    @EnvironmentObject var member:MemberStore
    var body: some View {
        VStack(alignment:.leading,spacing:12){
            HStack(alignment:.top,spacing:11){
                VStack(alignment:.leading,spacing:5){
                    HStack(spacing:5) {
                        if member.favorites.contains(line.playerKey) {Image(systemName:"star.fill").foregroundStyle(Ink.peach).font(.caption)}
                        Text(line.name).font(.headline.bold())
                    }
                    Text(line.eventName+"  ·  "+line.period).captionStyle()
                }
                Spacer(minLength:2)
                ScoreBadge(line:line)
            }
            HStack(alignment:.firstTextBaseline,spacing:7){
                Text(line.line.statText).font(.title.weight(.bold)).monospacedDigit()
                Text(line.stat).font(.subheadline.weight(.medium))
                Spacer(minLength:2)
                if let p=line.chance {
                    Text("\(line.sideTitle) \(p.oddsText)").font(.subheadline.bold()).foregroundStyle(line.side=="under" ? Ink.peach:Ink.sky).monospacedDigit()
                }
            }
            Divider()
            HStack(spacing:7){
                Text(line.book)
                if count>1 {Text("+\(count-1)").foregroundStyle(Ink.sky).bold()}
                Spacer(minLength:1)
                if let projection=line.projection{Text("Proj. \(projection.statText)").monospacedDigit().lineLimit(1)}
                if let n=line.history["l10"],let hits=n.hit(line.side){Text("·  L10 \(hits)/\(n.n)").monospacedDigit().lineLimit(1)}
                Image(systemName:"chevron.right").font(.caption2.bold())
            }.captionStyle()
        }.panel().contentShape(Rectangle())
    }
}
struct SportTabs:View {
    @EnvironmentObject var member:MemberStore
    let sports:[String]
    var body:some View {
        ScrollViewReader{ proxy in
            ScrollView(.horizontal,showsIndicators:false){
                HStack(spacing:8){
                    ForEach(sports,id:\.self){ key in
                        let active=member.sport==key
                        Button{ Task{await member.selectSport(key)} } label:{
                            Text(Sport.title(key)).font(.subheadline.bold()).padding(.horizontal,17).frame(minHeight:44)
                                .foregroundStyle(active ? Ink.background:.white)
                                .background(active ? Ink.sky:Ink.surface,in:Capsule())
                        }.buttonStyle(.plain).id(key).accessibilityAddTraits(active ? .isSelected:[])
                    }
                }.padding(.horizontal,18)
            }.onChange(of:member.sport,initial:true){_,k in proxy.scrollTo(k,anchor:.center)}
        }
    }
}
struct BoardView: View {
    let saved:Bool
    let login:()->Void
    @EnvironmentObject var member:MemberStore
    @State private var query=""
    @State private var filter="All"
    @State private var selected:ResearchLine?
    @State private var info=false
    var rows:[ResearchLine] {
        if saved && !member.connected {return member.examples.filter{member.favorites.contains($0.playerKey)}}
        return member.active.filter{!saved || member.favorites.contains($0.playerKey)}
    }
    var body:some View {
        let source=rows
        let groups=Dictionary(grouping:source,by:\.family)
        let stats=Array(Set(source.map(\.stat))).sorted()
        let visible=source.filter{ row in
            let keep=filter=="All" || filter==row.stat || !stats.contains(filter)
            return keep && (query.isEmpty || [row.name,row.book,row.stat,row.eventName,row.role].joined(separator:" ").localizedCaseInsensitiveContains(query))
        }
        NavigationStack{
            ScrollView {
                LazyVStack(alignment:.leading,spacing:13) {
                    VStack(alignment:.leading,spacing:15){
                        HStack{
                            Mark()
                            Text(saved ? "Watchlist":"Prop Grader").font(.title2.bold()).tracking(-0.6)
                            Spacer()
                            Button {info=true} label:{Image(systemName:"info.circle").font(.title3).frame(width:44,height:44)}.tint(Ink.secondary).accessibilityLabel("How to read the board")
                        }
                        ModeBanner(login:login)
                        if let note=member.sessionMessage,!member.connected{Text(note).font(.footnote).foregroundStyle(Ink.peach)}
                    }.padding(.horizontal,18)
                    if !saved || member.connected {SportTabs(sports:member.sports)}
                    HStack(spacing:9){
                        Image(systemName:"magnifyingglass")
                        TextField("Player, stat or app",text:$query).autocorrectionDisabled().textInputAutocapitalization(.never)
                        if !query.isEmpty {Button{query=""}label:{Image(systemName:"xmark.circle.fill")}.accessibilityLabel("Clear search")}
                        Divider().frame(height:20)
                        Menu {
                            Picker("Market",selection:$filter){
                                Text("All stats").tag("All")
                                ForEach(stats,id:\.self){Text($0)}
                            }
                        } label:{Image(systemName:filter=="All" ? "line.3.horizontal.decrease.circle":"line.3.horizontal.decrease.circle.fill").frame(width:32,height:44)}.accessibilityLabel("Filter stats")
                    }.font(.subheadline).padding(.horizontal,13).background(Ink.surface,in:RoundedRectangle(cornerRadius:14)).padding(.horizontal,18)
                    VStack(alignment:.leading,spacing:7){
                        HStack{
                            Text(filter=="All" ? (saved ? "Saved players":"Player props") : filter).font(.headline)
                            Spacer()
                            Text("\(visible.count) \(visible.count==1 ? "line":"lines")").captionStyle()
                        }
                        if !visible.isEmpty{Text("Percentages are model estimates. L10 counts past results on that side.").captionStyle()}
                    }.padding(.horizontal,18)
                    if let message=member.errorText {
                        ContentUnavailableView{Label("Couldn’t load lines",systemImage:"arrow.clockwise.circle")} description:{Text(message)}actions:{Button("Retry"){Task{await member.refresh()}}}
                    }else if visible.isEmpty && !member.busy {
                        let searching = !query.isEmpty || filter != "All"
                        ContentUnavailableView{
                            Label(searching ? "No matches" : (saved ? "No saved lines here" : "No current lines"),systemImage:saved ? "star" : "chart.bar.xaxis")
                        } description:{
                            Text(searching ? "Change your search or clear the stat filter." : (saved ? "Star a player on a line detail. Saved players appear here when they have a line in this view." : "Try another sport or pull down to check for new lines."))
                        } actions:{
                            if searching{Button("Clear filters"){filter="All"; query=""}}
                        }
                    }
                    ForEach(visible){line in
                        Button{selected=line}label:{RowCard(line:line,count:groups[line.family]?.count ?? 1)}.buttonStyle(.plain)
                            .padding(.horizontal,18)
                            .accessibilityHint("View numbers and compare platforms")
                            .contextMenu {
                                Button(member.favorites.contains(line.playerKey) ? "Remove from watchlist":"Save player",systemImage:"star"){member.toggle(line)}
                            }
                    }
                    if member.connected && member.skipped>0 {Text("Showing standard upcoming lines. \(member.skipped) other rows excluded at the last read.").captionStyle().padding(.horizontal,18)}
                    if !member.connected {Text("Archived examples show how the board works. Results and estimates are distinct.").captionStyle().padding(.horizontal,18)}
                }.padding(.vertical,14)
            }
            .scrollDismissesKeyboard(.interactively)
            .baseScreen()
            .refreshable{await member.refresh()}
            .onChange(of:member.sport){_,_ in filter="All";query="";selected=nil}
            .onChange(of:member.connected){_,_ in filter="All";query="";selected=nil}
            .task {
#if DEBUG && targetEnvironment(simulator)
                let flags=ProcessInfo.processInfo.arguments
                if !saved,flags.contains("--archive-detail") {
                    try? await Task.sleep(for:.milliseconds(360))
                    selected=member.examples.first{$0.sport=="nfl" && $0.grade=="A"}
                }
                if !saved, flags.contains("--archive-nba"){await member.selectSport("nba")}
#endif
            }
            .navigationDestination(item:$selected){line in Detail(initialID:line.id,match:line.family)}
            .sheet(isPresented:$info){ReaderGuide()}
            .toolbar(.hidden,for:.navigationBar)
        }
    }
}
