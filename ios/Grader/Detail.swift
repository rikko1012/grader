import SwiftUI
import Charts

enum Ink {
    static let base=Color(red:0.043,green:0.049,blue:0.062)
    static let surface=Color(red:0.085,green:0.095,blue:0.11)
    static let blue=Color(red:0.42,green:0.80,blue:1)
    static let orange=Color(red:1,green:0.70,blue:0.44)
    static let muted=Color(red:0.68,green:0.71,blue:0.76)
}
struct ResearchSheet:View {
    let study:Study
    @State private var line:Double
    @State private var window=10
    @State private var raw=""
    @State private var custom=false
    @State private var focus:String?
    @State private var dragBounds:ClosedRange<Double>?
    @FocusState private var editing:Bool
    @AppStorage(PhoneFeedback.mutedKey) private var mutedFeedback=false
    @Environment(\.accessibilityReduceMotion) private var still
    @Environment(\.dismiss) private var close
    init(study:Study){
        self.study=study
        _line=State(initialValue:study.target)
        _custom=State(initialValue:study.samples.isEmpty)
        _window=State(initialValue:min(study.samples.count,10))
    }
    var body:some View{
        let numbers=Split.numbers(raw)
        let own=(numbers ?? []).enumerated().map{Sample(label:"Result \($0.offset+1)",value:$0.element)}
        let source=custom ? own:study.samples
        let options=Split.windows(source.count)
        let selected=options.contains(window) ? window:source.count
        let shown=Array(source.suffix(selected))
        NavigationStack {
            ScrollView{
                VStack(alignment:.leading,spacing:20){
                    if study.title != "Line Lab" {
                        Text(study.title).font(.title.bold()).tracking(-0.65)
                        Text(study.subtitle).font(.subheadline).foregroundStyle(Ink.muted).padding(.top,-15)
                        if let note=study.historyNote,!note.isEmpty,!custom {
                            Label(note,systemImage:"clock").font(.footnote).foregroundStyle(Ink.muted)
                        }
                        if let url=study.link{
                            ShareLink(item:url){Label("Share original line · "+study.target.label,systemImage:"square.and.arrow.up")}.font(.subheadline.weight(.medium))
                        }
                    }
                    if !study.samples.isEmpty{
                        Picker("Source",selection:$custom){Text("This player").tag(false);Text("My numbers").tag(true)}
                            .pickerStyle(.segmented).onChange(of:custom){_,v in editing=false;focus=nil;window=v ? own.count:min(study.samples.count,10)}
                    }
                    if custom{
                        VStack(alignment:.leading,spacing:9){
                            Text("Past results").font(.headline)
                            TextField("Enter results, oldest first",text:$raw,axis:.vertical)
                                .keyboardType(.numbersAndPunctuation).lineLimit(2...6).focused($editing)
                                .padding(14).background(Ink.surface,in:RoundedRectangle(cornerRadius:12))
                            Text(!raw.isEmpty && numbers==nil ? "Check the numbers. Use up to 50 results.":"Use spaces or commas. Your entries stay on this phone until you close this sheet.")
                                .font(.footnote).foregroundStyle(!raw.isEmpty && numbers==nil ? Ink.orange:Ink.muted)
                        }
                    }
                    VStack(alignment:.leading,spacing:10){
                        HStack(alignment:.center) {
                            VStack(alignment:.leading,spacing:4) {
                                Text("Test line").foregroundStyle(Ink.muted).font(.subheadline)
                                Text(line.label).font(.system(size:37,weight:.bold)).contentTransition(.numericText()).minimumScaleFactor(0.6).lineLimit(1)
                            }
                            Spacer()
                            Stepper("Test line",value:$line,in:-10000...10000,step:0.5)
                                .labelsHidden().accessibilityLabel("Step by half a point").accessibilityValue(line.label)
                                .frame(minHeight:44)
                        }
                        let domain=Split.bounds(source.map(\.value),target:study.target,current:line)
                        Slider(value:$line,in:dragBounds ?? domain,step:0.5,onEditingChanged:{active in
                            dragBounds=active ? domain:nil
                        })
                            .frame(minHeight:44)
                            .accessibilityLabel("Test line").accessibilityValue(line.label)
                        if !study.samples.isEmpty || study.link != nil {
                            Button {line=study.target} label:{
                                Label("Reset to "+study.target.label,systemImage:"arrow.counterclockwise")
                                    .font(.subheadline.weight(.medium)).frame(minHeight:44)
                            }.disabled(line==study.target)
                        }
                    }.padding(16).background(Ink.surface,in:RoundedRectangle(cornerRadius:16))
                    if options.count>1 {
                        Picker("History",selection:Binding(get:{selected},set:{window=$0;focus=nil})){
                            ForEach(options,id:\.self){n in Text(n==source.count ? "All \(n)":"L\(n)").tag(n)}
                        }.pickerStyle(.segmented)
                    }
                    if let stats=Split(shown.map(\.value),line:line){
                        Results(points:shown,summary:stats,line:line,focus:$focus)
                            .sensoryFeedback(.selection,trigger:focus){old,new in !mutedFeedback && new != nil && new != old}
                        if !custom,line != study.target,let original=Split(shown.map(\.value),line:study.target) {
                            Text("Original line \(study.target.label)   ·   \(original.above) above, \(original.ties) tied, \(original.below) below")
                                .font(.footnote).foregroundStyle(Ink.muted)
                        }
                    }
                    Text("Historical counts only. Adjusting this line has no effect on the live grade, projection or slip.")
                        .foregroundStyle(Ink.muted).font(.footnote)
                }.padding(18).monospacedDigit()
            }
            .onChange(of:raw){_,_ in focus=nil}
            .transaction{if still {$0.animation=nil}}
            .scrollDismissesKeyboard(.interactively)
            .background(Ink.base).navigationTitle("Line Lab").navigationBarTitleDisplayMode(.inline)
            .toolbar{
                ToolbarItem(placement:.confirmationAction){Button("Done"){close()}}
                ToolbarItemGroup(placement:.keyboard){Spacer();Button("Done"){editing=false}}
            }
        }.tint(Ink.blue).preferredColorScheme(.dark)
    }
}
private struct Results:View {
    let points:[Sample]
    let summary:Split
    let line:Double
    @Binding var focus:String?
    var body:some View {
        let low=min(0,line,points.map(\.value).min() ?? 0)
        let high=max(1,line,points.map(\.value).max() ?? 1)
        let pad=(high-low)*0.12
        let selected=focus.flatMap{Int($0)}.flatMap{points.indices.contains($0) ? $0 : nil}
        VStack(alignment:.leading,spacing:12) {
            ViewThatFits(in:.horizontal) {
                HStack {
                    Text("\(summary.above) above").foregroundStyle(Ink.blue).fixedSize()
                    Spacer();Text("\(summary.ties) tied").foregroundStyle(Ink.muted).fixedSize()
                    Spacer();Text("\(summary.below) below").foregroundStyle(Ink.orange).fixedSize()
                }
                VStack(alignment:.leading,spacing:4){
                    Text("\(summary.above) above").foregroundStyle(Ink.blue)
                    Text("\(summary.ties) tied").foregroundStyle(Ink.muted)
                    Text("\(summary.below) below").foregroundStyle(Ink.orange)
                }
            }.font(.subheadline.bold()).accessibilityElement(children:.combine)
            Chart{
                ForEach(points.indices,id:\.self){i in
                    let p=points[i]
                    let c=p.value>line ? Ink.blue : p.value<line ? Ink.orange:Ink.muted
                    if p.value==0 {
                        PointMark(x:.value("Game",String(i)),y:.value("Result",0)).foregroundStyle(c)
                            .accessibilityLabel(p.label).accessibilityValue("Zero")
                    }else{
                        BarMark(x:.value("Game",String(i)),y:.value("Result",p.value),width:.ratio(0.72))
                            .cornerRadius(4).foregroundStyle(c.gradient).opacity(selected == nil || selected==i ? 1:0.5)
                            .accessibilityLabel(p.label).accessibilityValue(p.value.label)
                    }
                }
                RuleMark(y:.value("Line",line)).lineStyle(.init(lineWidth:1.35,dash:[4,3])).foregroundStyle(.white)
            }.chartXScale(domain:points.indices.map{String($0)}).chartXAxis(.hidden)
                .chartYScale(domain:(low-pad)...(high+pad)).chartXSelection(value:$focus).frame(height:180)
            if let selected {
                let result=points[selected]
                Text((result.label.isEmpty ? "Result \(selected+1)":result.label)+" · "+result.value.label)
                    .font(.subheadline.bold())
            } else {
                Text("Touch the chart to inspect a result.").font(.footnote).foregroundStyle(Ink.muted)
            }
            Text("Mean \(summary.average.label)  ·  Median \(summary.median.label)").font(.subheadline).foregroundStyle(Ink.muted)
        }
    }
}
