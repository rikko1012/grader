import SwiftUI
import WebKit

@MainActor final class PhoneActions: NSObject, UIApplicationDelegate, ObservableObject {
    static let requests=ActionInbox()
    func application(_ application:UIApplication,configurationForConnecting connectingSceneSession:UISceneSession, options:UIScene.ConnectionOptions) -> UISceneConfiguration {
        if let action=options.shortcutItem {Self.requests.receive(action)}
        let config=UISceneConfiguration(name:nil,sessionRole:connectingSceneSession.role)
        config.delegateClass=PhoneScene.self
        return config
    }
}
@MainActor final class ActionInbox:ObservableObject {
    @Published var next:String?
    func receive(_ shortcut:UIApplicationShortcutItem){
        if let key=shortcut.type.split(separator:".").last.map(String.init),Site.shortcuts[key] != nil || key=="lab" {next=key}
    }
}
final class PhoneScene:NSObject,UIWindowSceneDelegate {
    func windowScene(_ windowScene:UIWindowScene,performActionFor shortcutItem:UIApplicationShortcutItem,completionHandler:@escaping (Bool)->Void){
        PhoneActions.requests.receive(shortcutItem)
        completionHandler(true)
    }
}
@main struct GraderApp:App {
    @UIApplicationDelegateAdaptor(PhoneActions.self) var actions
    @StateObject private var live=GraderSession()
    @ObservedObject private var inbox=PhoneActions.requests
    @Environment(\.scenePhase) private var phase
    @State private var started=false
    var body:some Scene{
        WindowGroup {
            SessionView(live:live)
                .preferredColorScheme(.dark)
                .task {
                    guard !started else{return}
                    started=true
                    let first=inbox.next;inbox.next=nil
                    await live.start(first)
                }
                .onContinueUserActivity(NSUserActivityTypeBrowsingWeb){activity in
                    if let url=activity.webpageURL{live.openShared(url)}
                }
                .onOpenURL{url in live.openShared(url)}
                .onChange(of:inbox.next){_,action in
                    guard started,let action else{return}
                    inbox.next=nil;Task{await live.quickAction(action)}
                }
                .onChange(of:phase){_,p in
                    if p == .active,started,live.issue != nil{live.retry()}
                    if p == .active,started{Task{await live.returned()}}
                }
        }
    }
}

struct ProductView:UIViewRepresentable {
    let session:GraderSession
    func makeUIView(context:Context)->WKWebView{session.web}
    func updateUIView(_ uiView:WKWebView,context:Context){}
}
struct FileShare:UIViewControllerRepresentable {
    let item:URL
    func makeUIViewController(context:Context)->UIActivityViewController {UIActivityViewController(activityItems:[item],applicationActivities:nil)}
    func updateUIViewController(_ controller:UIActivityViewController,context:Context){}
    static func dismantleUIViewController(_ uiViewController:UIActivityViewController,coordinator:()){ }
}
// Same ink as the native launch screen and company mark used by the board.
// No timed splash. A slower connection progressively offers offline research.
private struct ConnectionView:View {
    @ObservedObject var live:GraderSession
    @Environment(\.accessibilityReduceMotion) private var still
    @State private var extended=false
    private var readyForLab:Bool { extended || live.reconnecting || live.issue != nil }
    var body:some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(spacing:22) {
                    Image("GraderMark").resizable().frame(width:68,height:68)
                        .shadow(color:Ink.blue.opacity(0.12),radius:20,y:6)
                        .accessibilityHidden(true)
                    if let issue=live.issue {
                        Text("Couldn’t open Prop Grader").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                        Text(issue).foregroundStyle(Ink.muted).fixedSize(horizontal:false,vertical:true)
                        Button {live.retry()} label:{
                            Label("Try again",systemImage:"arrow.clockwise")
                                .frame(maxWidth:.infinity,minHeight:44)
                                .foregroundStyle(Ink.base)
                        }.buttonStyle(.borderedProminent).font(.headline)
                    } else {
                        Text("Prop Grader").font(.title.bold()).tracking(-0.7).accessibilityAddTraits(.isHeader)
                        ProgressView().tint(Ink.blue)
                            .accessibilityLabel(live.reconnecting ? "Reconnecting":"Opening Prop Grader")
                        if live.reconnecting {
                            Text("Reconnecting automatically").font(.subheadline).foregroundStyle(Ink.muted)
                        }
                    }
                    if readyForLab && !live.signingIn && !live.signingOut {
                        Button {live.study = .empty} label:{
                            Label("Use Line Lab offline",systemImage:"chart.bar")
                                .frame(maxWidth:.infinity,minHeight:44)
                        }.buttonStyle(.bordered)
                        if live.issue != nil {
                            Button("iPhone options"){live.options=true}.frame(minHeight:44)
                        }
                    }
                }
                .frame(maxWidth:360)
                .padding(.horizontal,24).padding(.vertical,34)
                .frame(maxWidth:.infinity,minHeight:geometry.size.height)
                .multilineTextAlignment(.center)
                .animation(still ? nil:.easeOut(duration:0.22),value:readyForLab)
            }.scrollBounceBehavior(.basedOnSize)
        }
        .background(Ink.base).tint(Ink.blue)
        .task(id:live.issue){
            extended=false
            guard live.issue==nil else{return}
            do{try await Task.sleep(for:.seconds(4))}catch{return}
            extended=true
        }
    }
}
struct SessionView:View {
    @ObservedObject var live:GraderSession
    @Environment(\.scenePhase) private var phase
    @State private var fileToRemove:URL?
    @State private var clear=false
    @AppStorage(PhoneFeedback.mutedKey) private var mutedFeedback=false
    var body:some View{
        ZStack{
            Ink.base.ignoresSafeArea()
            VStack(spacing:0){
                // Only for a page without a way back of its own. Not while signing in: Whop's sheet has its own close button, and a bar
                // that comes and goes pushed the whole page down and up again.
                if live.auxPage && !live.signingIn {
                    HStack{
                        Button{live.goBack()}label:{Label("Back",systemImage:"chevron.left").frame(minHeight:44)}
                            .keyboardShortcut(.cancelAction)
                            .accessibilityAction(.escape){live.goBack()}
                        Spacer()
                    }.padding(.horizontal,12).tint(Ink.blue)
                }
                ProductView(session:live).id(live.revision)
                    .frame(maxWidth:.infinity,maxHeight:.infinity)
            }
            .accessibilityHidden(live.issue != nil || live.loading)
            .allowsHitTesting(live.issue==nil && !live.loading)
            if live.issue != nil || live.loading {
                if live.issue==nil && live.welcome && !live.reconnecting {OpeningBoard()}
                else {ConnectionView(live:live)}
            }else if live.signingIn {
                VStack{
                    Spacer()
                    HStack(spacing:12){
                        ProgressView().tint(Ink.blue)
                        Text("Opening sign in").font(.subheadline.weight(.semibold))
                        Button("Cancel"){live.goBack()}.frame(minHeight:44)
                    }.padding(.horizontal,18).background(Ink.base,in:Capsule()).overlay(Capsule().stroke(Ink.muted.opacity(0.35)))
                        .padding(.bottom,28)
                }.tint(Ink.blue)
            }
            // .inactive too meant a black screen behind every system window: the sign-in sheet, a notification pulled down, an Apple prompt.
            if phase == .background{Ink.base.ignoresSafeArea().accessibilityHidden(true)}
        }
        .sheet(isPresented:$live.showPlans,onDismiss:{live.subscriptions.left()}){SubscriptionSheet(access:live.subscriptions)}
        .sheet(item:$live.study){study in
            ResearchSheet(study:study).presentationDragIndicator(.visible)
        }
        .sheet(isPresented:Binding(get:{live.share != nil},set:{if !$0{live.share=nil}}),onDismiss:{
            if let file=fileToRemove {try? FileManager.default.removeItem(at:file);fileToRemove=nil}
        }){if let url=live.share{FileShare(item:url).onAppear{fileToRemove=url}}}
        .confirmationDialog("On this iPhone",isPresented:$live.options,titleVisibility:.visible){
            Button("Refresh"){live.refresh()}
            Button("Open Line Lab"){live.study = .empty}
            Button(mutedFeedback ? "Turn on tap feedback":"Turn off tap feedback"){mutedFeedback.toggle()}
            Button("Manage Apple subscription"){live.appleAction("manage")}
            Button("Restore Apple purchases"){live.appleAction("restore")}
            Button("My picks"){Task{await live.quickAction("picks")}}
            Button("Sign out and clear website data",role:.destructive){clear=true}
            Button("Cancel",role:.cancel){}
        }
        .alert("Sign out on this iPhone?",isPresented:$clear) {
            Button("Cancel",role:.cancel){}
            Button("Sign out",role:.destructive){Task{await live.reset()}}
        } message:{Text("Clears sessions, preferences and unsynced drafts on this phone. Saved account data and your membership stay active.")}
        .alert(item:$live.dialog){d in
            if let decline=d.decline{
                return Alert(title:Text("Prop Grader"),message:Text(d.message),primaryButton:.default(Text("Continue"),action:d.accept),secondaryButton:.cancel(Text("Cancel"),action:decline))
            }
            return Alert(title:Text("Prop Grader"),message:Text(d.message),dismissButton:.default(Text("OK"),action:d.accept))
        }
    }
}
