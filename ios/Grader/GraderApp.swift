import SwiftUI
import UserNotifications
import WebKit

@MainActor final class PhoneActions: NSObject, UIApplicationDelegate, ObservableObject {
    static let requests=ActionInbox()
    func application(_ application:UIApplication,didFinishLaunchingWithOptions launchOptions:[UIApplication.LaunchOptionsKey:Any]?=nil)->Bool {
        UNUserNotificationCenter.current().delegate=NoticeTaps.shared       // before the launch is over, or the tap that opened the app is lost
        return true
    }
    func application(_ application:UIApplication,didRegisterForRemoteNotificationsWithDeviceToken deviceToken:Data) {
        PhoneNotices.shared.arrived(deviceToken)
    }
    func application(_ application:UIApplication,didFailToRegisterForRemoteNotificationsWithError error:Error) {
        PhoneNotices.shared.refused()
    }
    func application(_ application:UIApplication,configurationForConnecting connectingSceneSession:UISceneSession, options:UIScene.ConnectionOptions) -> UISceneConfiguration {
        if let action=options.shortcutItem {Self.requests.receive(action)}
        if let response=options.notificationResponse {Self.requests.receive(NoticeTap(response))}
        let config=UISceneConfiguration(name:nil,sessionRole:connectingSceneSession.role)
        config.delegateClass=PhoneScene.self
        return config
    }
}
@MainActor final class ActionInbox:ObservableObject {
    @Published var next:String?
    @Published var page:String?              // of a tapped notification
    private var tapped=Set<String>()
    func receive(_ tap:NoticeTap) {
        guard tapped.insert(tap.id).inserted,let path=tap.path else{return}
        page=path
    }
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
                    if let path=inbox.page{inbox.page=nil;await live.openNotice(path)}        // kept until the start below opens it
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
                .onChange(of:inbox.page){_,path in
                    guard started,let path else{return}
                    inbox.page=nil;Task{await live.openNotice(path)}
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
    @State private var nextOption:PhoneAction?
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
        .sheet(isPresented:$live.options, onDismiss: finishOptions) {
            PhoneOptions { choice in
                guard live.options,nextOption == nil else{return}
                nextOption=choice
                live.options=false
            }
        }
        .alert(item:$live.dialog){d in
            if let decline=d.decline{
                return Alert(title:Text("Prop Grader"),message:Text(d.message),primaryButton:.default(Text("Continue"),action:d.accept),secondaryButton:.cancel(Text("Cancel"),action:decline))
            }
            return Alert(title:Text("Prop Grader"),message:Text(d.message),dismissButton:.default(Text("OK"),action:d.accept))
        }
    }
    // Present the next sheet only after the first sheet has fully disappeared.
    // A swipe or Done with no chosen action is always a no-op.
    private func finishOptions() {
        guard let choice=nextOption else{return}
        nextOption=nil
        switch choice {
        case .refresh: live.refresh()
        case .lab: live.study = .empty
        case .picks: Task { await live.quickAction("picks") }
        case .manage: live.appleAction("manage")
        case .restore: live.appleAction("restore")
        case .clear: Task { await live.reset() }
        }
    }
}

// UserDefaults is device-local. This preference never grants access. It
// controls only an unsolicited check for a plan when there is no session.
enum PhoneSignIn {
    static let manualKey = "pg.phone.apple.manual"
    static var automatic: Bool { !UserDefaults.standard.bool(forKey: manualKey) }
}

private enum PhoneAction {
    case refresh, lab, picks, manage, restore, clear
}

private struct PhoneOptions: View {
    let choose: (PhoneAction) -> Void
    @Environment(\.dismiss) private var close
    @AppStorage(PhoneFeedback.mutedKey) private var muted = false
    @AppStorage(PhoneSignIn.manualKey) private var manual = false
    @State private var confirm = false
    private var version: String {
        let values = Bundle.main.infoDictionary
        let release = values?["CFBundleShortVersionString"] as? String ?? ""
        let build = values?["CFBundleVersion"] as? String ?? ""
        return "Prop Grader \(release) (\(build))"
    }
    var body: some View {
        NavigationStack {
            List {
                Section {
                    action(.lab, "Line Lab", "chart.bar.xaxis")
                    action(.picks, "My picks", "checkmark.circle")
                    action(.refresh, "Refresh", "arrow.clockwise")
                    Toggle(isOn: Binding(get: { !muted }, set: { muted = !$0 })) {
                        Label("Tap feedback", systemImage: "waveform")
                    }
                    .frame(minHeight: 44)
                } header: { Text("Board") }
                .listRowBackground(Ink.surface)

                Section {
                    Toggle(isOn: Binding(get: { !manual }, set: { manual = !$0 })) {
                        Label("Automatic sign-in", systemImage: "person.crop.circle.badge.checkmark")
                    }
                    .frame(minHeight: 44)
                    action(.manage, "Manage subscription", "creditcard")
                    action(.restore, "Restore purchases", "arrow.counterclockwise")
                } header: { Text("App Store") } footer: {
                    Text(manual
                         ? "Automatic sign-in is off on this iPhone. After signing out, use Restore purchases to open your Apple plan."
                         : "Your active App Store plan can open your board when you launch the app. On a shared iPhone, turn this off before signing out.")
                    .foregroundStyle(Ink.muted)
                }
                .listRowBackground(Ink.surface)

                Section {
                    Button(role: .destructive) { confirm = true } label: {
                        Label("Sign out and clear data", systemImage: "rectangle.portrait.and.arrow.right")
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                    .tint(.red)
                } footer: { Text(version).foregroundStyle(Ink.muted).accessibilityLabel(version) }
                .listRowBackground(Ink.surface)
            }
            .listStyle(.insetGrouped)
            .scrollContentBackground(.hidden)
            .background(Ink.base)
            .navigationTitle("iPhone options")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { close() } }
            }
            .alert("Sign out on this iPhone?", isPresented: $confirm) {
                Button("Cancel", role: .cancel) {}
                Button("Sign out", role: .destructive) { choose(.clear) }
            } message: {
                Text("This clears website sessions, local preferences and unsynced drafts. Your membership and saved account data stay intact." +
                     (manual ? "" : " Your Apple plan can sign you in again at the next launch."))
            }
            .tint(Ink.blue)
        }
        .presentationDragIndicator(.visible)
    }
    private func action(_ choice: PhoneAction, _ title: String, _ symbol: String) -> some View {
        Button { choose(choice) } label: {
            HStack(spacing: 8) {
                Label {
                    Text(title).foregroundStyle(.primary)
                } icon: {
                    Image(systemName: symbol).foregroundStyle(Ink.blue)
                }
                Spacer(minLength: 8)
                if choice != .refresh {
                    Image(systemName: "chevron.right").font(.caption.weight(.semibold))
                        .foregroundStyle(Ink.muted).accessibilityHidden(true)
                }
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}
