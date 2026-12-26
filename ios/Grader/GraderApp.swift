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
struct SessionView:View {
    @ObservedObject var live:GraderSession
    @Environment(\.scenePhase) private var phase
    @State private var fileToRemove:URL?
    @State private var clear=false
    var body:some View{
        ZStack{
            Ink.base.ignoresSafeArea()
            VStack(spacing:0){
                // Only for a page without a way back of its own. Not while signing in: Whop's sheet has its own close button, and a bar
                // that comes and goes pushed the whole page down and up again.
                if live.auxPage && !live.signingIn {
                    HStack{
                        Button{live.goBack()}label:{Label("Back",systemImage:"chevron.left").frame(minHeight:44)}
                        Spacer()
                    }.padding(.horizontal,12).tint(Ink.blue)
                }
                ProductView(session:live).id(live.revision)
                    .frame(maxWidth:.infinity,maxHeight:.infinity)
            }
            if let issue=live.issue {
                VStack(spacing:18){
                    Image(systemName:"wifi.exclamationmark").font(.system(size:38)).foregroundStyle(Ink.blue)
                    Text("Cannot refresh Prop Grader").font(.title2.bold())
                    Text(issue).foregroundStyle(Ink.muted)
                    Button("Try again"){live.retry()}.buttonStyle(.borderedProminent).controlSize(.large)
                    Button("Use Line Lab offline"){live.study = .empty}
                    Button("iPhone options"){live.options=true}
                }.tint(Ink.blue).multilineTextAlignment(.center).padding(30)
                    .frame(maxWidth:.infinity,maxHeight:.infinity).background(Ink.base)
            }else if live.loading {
                if live.welcome {OpeningBoard()}
                else if live.reconnecting {
                    ZStack {
                        Ink.base
                        VStack(spacing:16) {
                            ProgressView().tint(Ink.blue)
                            Text("Reconnecting to Prop Grader").font(.headline)
                            Text("Trying again automatically.").foregroundStyle(Ink.muted)
                            Button("Use Line Lab offline"){live.study = .empty}.tint(Ink.blue)
                        }.padding(24).multilineTextAlignment(.center)
                    }
                }
                else {ZStack{Ink.base;ProgressView().tint(Ink.blue).accessibilityLabel("Opening Prop Grader")}}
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
        .sheet(item:$live.study){study in ResearchSheet(study:study)}
        .sheet(isPresented:Binding(get:{live.share != nil},set:{if !$0{live.share=nil}}),onDismiss:{
            if let file=fileToRemove {try? FileManager.default.removeItem(at:file);fileToRemove=nil}
        }){if let url=live.share{FileShare(item:url).onAppear{fileToRemove=url}}}
        .confirmationDialog("On this iPhone",isPresented:$live.options,titleVisibility:.visible){
            Button("Refresh"){live.refresh()}
            Button("Open Line Lab"){live.study = .empty}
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
