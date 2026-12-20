import SwiftUI

@main
struct GraderApp: App {
    @StateObject private var member=MemberStore()
    @Environment(\.scenePhase) private var phase
    @State private var login=false
    @State private var activeTab=0
    @State private var generation=0
    var body:some Scene{
        WindowGroup {
            TabView(selection:$activeTab){
                BoardView(saved:false,login:{login=true}).tabItem{Label("Board",systemImage:"rectangle.grid.1x2")}.tag(0)
                BoardView(saved:true,login:{login=true}).tabItem{Label("Watchlist",systemImage:"star")}.tag(1)
                LineLab().id(generation).tabItem{Label("Line Lab",systemImage:"chart.xyaxis.line")}.tag(2)
                Profile(login:{login=true}).tabItem{Label("Account",systemImage:"person.crop.circle")}.tag(3)
            }
            .environmentObject(member)
            .onReceive(NotificationCenter.default.publisher(for:Notification.Name("resetResearch"))){_ in generation+=1}
            .tint(Ink.sky).preferredColorScheme(.dark)
            .sheet(isPresented:$login){
                NavigationStack{
                    VStack(spacing:0){
                        Text("Sign in with your existing Whop membership email.").font(.footnote).padding(14)
                        MemberLogin {ok,message in
                            login=false
                            if ok{
                                Task{await member.verify(); if member.connected{activeTab=0}}
                            } else{member.sessionMessage=message}
                        }
                    }
                    .navigationTitle("Whop sign-in").navigationBarTitleDisplayMode(.inline)
                    .toolbar{ToolbarItem(placement:.cancellationAction){Button("Cancel"){login=false}}}
                }
            }
            .task {
#if DEBUG && targetEnvironment(simulator)
                let flags=ProcessInfo.processInfo.arguments
                if flags.contains("--archive-lab") {activeTab=2}
                if flags.contains("--archive-saved") {
                    member.favorites=Set(member.examples.filter{$0.playerID=="nfl-demo-0" || $0.playerID=="nba-demo-1"}.map(\.playerKey))
                    activeTab=1
                }
#endif
                await member.verify(silent:true)
            }
            .task(id:member.nextExpiry) {
                // A row expires even when the connection stalls or every poll returns 304.
                guard let deadline=member.nextExpiry else{return}
                do {try await Task.sleep(for:.seconds(max(0,deadline.timeIntervalSinceNow)))} catch{return}
                if !Task.isCancelled {member.pruneExpired()}
            }
            .task(id:phase) {
                guard phase == .active else{return}
                if member.connected {member.pruneExpired();await member.refresh()}
                while !Task.isCancelled {
                    do{try await Task.sleep(for:.seconds(45))}catch{return}
                    if phase == .active && member.connected && activeTab < 2 {await member.refresh()}
                }
            }
        }
    }
}

struct LineLab: View {
    @State private var inputs=""
    @State private var resetID=0
    @State private var limit=5.5
    @State private var archived=true
    @State private var window=10
    @FocusState private var editing:Bool
    private var sample:[ResultPoint]{ResearchLine.bundled().first{$0.sport=="nfl" && !$0.games.isEmpty}?.games ?? []}
    var body: some View {
        let numbers=Split.numbers(inputs)
        let all=archived ? sample : (numbers ?? []).enumerated().map{ResultPoint(label:"Game \($0.offset+1)",value:$0.element)}
        let values=Split.slice(all,window:window)
        NavigationStack{
            ScrollView{
                VStack(alignment:.leading,spacing:16){
                    Text("Line Lab").font(.largeTitle.bold()).tracking(-0.8)
                    Text("See how half a point changes the same set of results.").foregroundStyle(Ink.secondary)
                    Picker("Source",selection:$archived){Text("NFL example").tag(true);Text("My numbers").tag(false)}.pickerStyle(.segmented)
                        .onChange(of:archived){_,flag in editing=false;limit=5.5;window=flag ? 10:(numbers ?? []).count}
                    if archived{
                        Label("Receptions  ·  Dec 17, 2026 archive",systemImage:"clock.arrow.circlepath").captionStyle()
                    }else{
                        VStack(alignment:.leading,spacing:10){
                            Text("Past results").font(.headline)
                            TextField("Separate results with spaces",text:$inputs,axis:.vertical)
                                .keyboardType(.numbersAndPunctuation).focused($editing)
                                .lineLimit(2...5).padding(12).background(Ink.raised,in:RoundedRectangle(cornerRadius:12))
                                .onChange(of:inputs){_,s in if s.count>600{inputs=String(s.prefix(600))};window=Split.numbers(s)?.count ?? 0}
                            Text("Enter up to 50 results in order, oldest first. Use a period for decimals. Values stay on this device.").captionStyle()
                            if !inputs.isEmpty,numbers==nil {Text("Check the values. Use numbers from −10,000 to 10,000.").foregroundStyle(Ink.peach).font(.footnote)}
                            HStack{
                                Button("Clear"){inputs="";resetID+=1}.disabled(inputs.isEmpty)
                                Spacer()
                                if let median=Split(values.map(\.value),line:limit)?.median {
                                    Button("Use nearest half to median"){limit=(median*2).rounded()/2; editing=false}
                                }
                            }.font(.subheadline.bold())
                        }.panel()
                    }
                    VStack(alignment:.leading,spacing:14){
                        HStack{
                            VStack(alignment:.leading,spacing:4){
                                Text("TEST LINE").kicker().foregroundStyle(Ink.sky)
                                Text(limit.statText).font(.system(.largeTitle,design:.rounded).bold()).monospacedDigit()
                            }
                            Spacer()
                            Stepper("Change line by half",value:$limit,in:(archived ? 0.0...10.0 : -10000.0...10000.0),step:0.5).labelsHidden()
                                .accessibilityValue(limit.statText)
                        }
                        if archived{Slider(value:$limit,in:0...10,step:0.5).accessibilityLabel("Receptions line")}
                        if all.count>5 {
                            Picker("History window",selection:$window) {
                                ForEach(Split.windows(all.count),id:\.self){n in
                                    Text(n==all.count ? "All \(n)":"L\(n)").tag(n)
                                }
                            }.pickerStyle(.segmented)
                        }
                        if let split=Split(values.map(\.value),line:limit){
                            Divider()
                            HStack{
                                Tile(title:"Above",value:"\(split.above)/\(split.total)",color:Ink.sky)
                                Tile(title:"Tied",value:String(split.ties))
                                Tile(title:"Below",value:"\(split.below)/\(split.total)",color:Ink.peach)
                            }
                            Text("\(split.total) results  ·  Average \(split.average.statText)  ·  Median \(split.median.statText)").captionStyle()
                        }
                    }.panel()
                    if !values.isEmpty {HistoryBars(points:values,line:limit,side:nil,fixedWindow:true).id("\(archived)-\(values.count)-\(resetID)").panel()}
                    Label("This is a history calculator. Changing the test line does not create a forecast or change a grade.",systemImage:"info.circle").captionStyle()
                }.padding(.horizontal,18).padding(.vertical,20)
            }.baseScreen().scrollDismissesKeyboard(.interactively)
                .toolbar{ToolbarItemGroup(placement:.keyboard){Spacer();Button("Done"){editing=false}}}
        }
    }
}
struct ReaderGuide:View {
    @Environment(\.dismiss)var dismiss
    var body:some View{
        NavigationStack {
            ScrollView{
                VStack(alignment:.leading,spacing:20){
                    ForEach([
                        ("Line","The number a player’s result is measured against. Select a platform to check the exact offer."),
                        ("Projection","The model’s expected total for that statistic and period."),
                        ("Estimate","The model’s chance of the displayed side. Where indicated, it excludes pushes."),
                        ("Letter or Lean","Letters are model bands for the sport. A Lean is a direction without a released letter. Neither guarantees an outcome."),
                        ("Recent results","L5, L10 and L20 count past results on the named side at this line. A tie is shown separately when available."),
                        ("Coverage","The member board reads standard upcoming offers. A sport can be empty between slates. Some markets have lines or estimates only."),
                        ("Watchlist","Tap the star on a line. Member favorites are shown for the selected sport when they have a current offer. Example favorites stay separate.")
                    ],id:\.0) { k,v in
                        VStack(alignment:.leading,spacing:6){Text(k).font(.headline);Text(v).font(.subheadline).foregroundStyle(Ink.secondary)}
                    }
                }.padding(20)
            }.baseScreen().navigationTitle("Reading a line").navigationBarTitleDisplayMode(.inline)
            .toolbar{ToolbarItem(placement:.confirmationAction){Button("Done"){dismiss()}}}
        }.preferredColorScheme(.dark)
    }
}
struct Profile:View {
    let login:()->Void
    @EnvironmentObject var store:MemberStore
    @State private var confirm=false
    @State private var guide=false
    var body:some View{
        NavigationStack{
            ScrollView{
                VStack(alignment:.leading,spacing:20) {
                    HStack{Mark();Text("Prop Grader").font(.title.bold())}
                    VStack(alignment:.leading,spacing:12){
                        Label(store.connected ? "Member access":"Research on the go",systemImage:store.connected ? "checkmark.seal.fill":"chart.bar").font(.title3.bold())
                        Text(store.connected ? "The board refreshes while you use it. Watchlist entries are kept locally." : "Use Line Lab and saved examples without an account. Existing members can connect their Whop account to check current lines.").font(.subheadline).foregroundStyle(Ink.secondary)
                        if !store.connected{Button("Member sign-in",action:login).buttonStyle(.borderedProminent).foregroundStyle(Ink.background).controlSize(.large).disabled(store.checking)}
                        if let note=store.sessionMessage {Text(note).foregroundStyle(Ink.peach).font(.footnote)}
                    }.frame(maxWidth:.infinity,alignment:.leading).panel()
                    VStack(alignment:.leading,spacing:16){
                        Button{guide=true}label:{Label("How to read a grade",systemImage:"book")}
                        Divider()
                        Text("Whop verifies your existing membership. Prop Grader uses your account ID, profile name, membership status and email if provided. Your watchlist and Line Lab entries stay on this phone.").captionStyle()
                        Link(destination:URL(string:"https://propsgrader.com/privacy")!){Label("Privacy",systemImage:"hand.raised")}
                        Link(destination:URL(string:"https://propsgrader.com/terms")!){Label("Terms",systemImage:"doc.plaintext")}
                        Link(destination:URL(string:"https://propsgrader.com/contact")!){Label("Support and data requests",systemImage:"envelope")}
                        Divider()
                        Button(role:.destructive){confirm=true}label:{Label("Sign out and clear local data",systemImage:"trash")}
                    }.frame(maxWidth:.infinity,alignment:.leading).panel()
                    Text("For adults only, subject to local age requirements. Prop Grader is a research tool. It does not take wagers or guarantee results.").captionStyle()
                    Text("Version \(Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0")  ·  1Time Esports").captionStyle()
                }.padding(18)
            }.baseScreen()
                .sheet(isPresented:$guide){ReaderGuide()}
                .confirmationDialog("Clear sign-in and watchlist on this device? Membership stays active.",isPresented:$confirm,titleVisibility:.visible){
                    Button("Sign out and clear",role:.destructive){Task{NotificationCenter.default.post(name:Notification.Name("resetResearch"),object:nil); await store.clear()}}
                    Button("Cancel",role:.cancel){}
                }
        }
    }
}
