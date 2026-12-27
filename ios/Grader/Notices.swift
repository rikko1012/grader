import UIKit
import UserNotifications
import WebKit

// Notifications (notify-1227). The website has the switch, the choices and the words (window.scoutPush). This is the phone's side of it:
//   window.pgPushOn = 1 before the page's own scripts: this copy of the app can receive notifications
//   the page posts {action: 'state' | 'ask' | 'off'} to webkit.messageHandlers.pgPush
//   the app calls window.pgPush({state: 'on' | 'off' | 'blocked', token, env, action}). `action` is the one that is answered. Without it
//   Apple gave this phone a new token by itself.
// Names and meaning stay as they are: the website is released many times a day, the app only through Apple.
enum NoticePage {
    static let name="pgPush"
    static let flag="if (window === window.top && location.origin === 'https://\(Site.callbackHost)') { window.pgPushOn = 1; }"
    static let tell="if (typeof window.pgPush === 'function') window.pgPush(said); return true;"
}

/// What the system knows about this phone: may it show notifications, and the address Apple gave it for them.
@MainActor final class PhoneNotices {
    static let shared=PhoneNotices()
    private static let key="pg.phone.notices"
    /// Switched on here by the person who is signed in now. The system's own permission outlives a sign-out, this does not.
    private(set) var on:Bool {
        get{UserDefaults.standard.bool(forKey:Self.key)}
        set{UserDefaults.standard.set(newValue,forKey:Self.key)}
    }
    /// Which of Apple's two services knows this copy.
    static let env:String = {
#if targetEnvironment(simulator)
        return "sandbox"
#else
        return Site.pushService(profile:Bundle.main.url(forResource:"embedded",withExtension:"mobileprovision").flatMap{try? Data(contentsOf:$0)})
#endif
    }()
    /// Called when Apple's address for this phone changes while nobody waits for it.
    var renewed:((String)->Void)?
    private var token:String?
    private var told:String?
    private var failed=false
    private var waiting=0

    func arrived(_ data:Data) {
        guard on else{return}                // switched off while Apple was asked
        let now=data.map{String(format:"%02x",$0)}.joined()
        token=now
        if waiting==0,now != told {told=now;renewed?(now)}
    }
    func refused() {failed=true}
    /// 'blocked' = switched off in the iPhone's Settings: only the person can change that, there.
    func state() async -> String {
        switch await UNUserNotificationCenter.current().notificationSettings().authorizationStatus {
        case .denied: return "blocked"
        case .notDetermined: return "off"
        default: return on ? "on":"off"
        }
    }
    /// The system's question. It appears once in the life of an installation; after that iOS answers by itself.
    func ask() async -> Bool {
        let yes=(try? await UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.sound])) ?? false
        on=yes
        return yes
    }
    /// Apple's address for this phone. Nil: no connection, or a copy of the app that may not have one.
    func address(within seconds:TimeInterval) async -> String? {
        if token==nil {
            waiting+=1;failed=false
            UIApplication.shared.registerForRemoteNotifications()
            let end=Date().addingTimeInterval(seconds)
            while on,token==nil,!failed,Date()<end {try? await Task.sleep(for:.milliseconds(50))}
            waiting-=1
        }
        told=token
        return token
    }
    /// Switched off, or signed out: Apple delivers nothing to this phone any more, whatever our server knows.
    func stop() {
        guard on || token != nil else{return}
        on=false;token=nil;told=nil
        UIApplication.shared.unregisterForRemoteNotifications()
    }
}

/// While the app is open a notification is a banner without a sound. A tap on one hands its page to the app.
final class NoticeTaps:NSObject,UNUserNotificationCenterDelegate {
    static let shared=NoticeTaps()
    func userNotificationCenter(_ center:UNUserNotificationCenter,willPresent notification:UNNotification,
                                withCompletionHandler completionHandler:@escaping (UNNotificationPresentationOptions)->Void) {
        completionHandler([.banner,.list])
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,didReceive response:UNNotificationResponse,
                                withCompletionHandler completionHandler:@escaping ()->Void) {
        let tap=NoticeTap(response)
        DispatchQueue.main.async {
            MainActor.assumeIsolated{PhoneActions.requests.receive(tap)}
            completionHandler()
        }
    }
}
/// The system can name the tap that started the app twice, to the scene and to the delegate: `id` tells that it is one.
struct NoticeTap:Sendable {
    let id:String
    let path:String?
    init(id:String,path:String?) {self.id=id;self.path=path}
    init(_ response:UNNotificationResponse) {
        let notice=response.notification
        self.init(id:notice.request.identifier+"|\(notice.date.timeIntervalSince1970)",
                  path:response.actionIdentifier==UNNotificationDefaultActionIdentifier ? notice.request.content.userInfo["path"] as? String:nil)
    }
}

extension GraderSession {
    /// A question of the member page. The answer goes to that page and to no other.
    func notices(_ action:String,page asker:PageTicket) {
        let phone=PhoneNotices.shared
        phone.renewed={[weak self] token in
            guard let self else{return}
            let page=self.ticket
            Task{await self.sayNotices("on",token:token,to:page)}
        }
        switch action {
        case "ask":
            // The system's question only follows a real tap of the last two seconds. Without one the page hears how things stand.
            guard canUseApple,takeGesture() else{answerNotices(action,to:asker,within:5);return}
            Task{
                var token:String?
                if await phone.ask() {token=await phone.address(within:20)}
                // Signed out while Apple was asked, or no address: this phone is not on.
                if token==nil || !phone.on {phone.stop()}
                let state=await phone.state()
                await sayNotices(state,token:state=="on" ? token:nil,action:action,to:asker)
            }
        case "off":
            phone.stop()
            Task{await sayNotices("off",action:action,to:asker)}
        case "state": answerNotices(action,to:asker,within:5)
        default: return
        }
    }
    private func answerNotices(_ action:String,to asker:PageTicket,within seconds:TimeInterval) {
        Task{
            let phone=PhoneNotices.shared
            var state=await phone.state(),token:String?
            if state=="on" {
                token=await phone.address(within:seconds)
                if !phone.on{state="off";token=nil}
            }
            await sayNotices(state,token:token,action:action,to:asker)
        }
    }
    private func sayNotices(_ state:String,token:String?=nil,action:String?=nil,to asker:PageTicket) async {
        guard let w=asker.web,w===web,asker.page==ticket.page,let shown=w.url,Site.https(shown),Site.memberHost(shown.host) else{return}
        var said:[String:Any]=["state":state,"env":PhoneNotices.env]
        if let token{said["token"]=token}else{said["token"]=NSNull()}
        if let action{said["action"]=action}
        _=try? await w.callAsyncJavaScript(NoticePage.tell,arguments:["said":said],in:nil,contentWorld:.page)
    }
    /// A tapped notification opens its page the way a shared line opens: after a sign-in or a sign-out that is under way, and if this phone has
    /// no session, on the board of the plan Apple names.
    func openNotice(_ path:String) async {
        guard let target=Site.notice(path) else{return}
        openPage(target)
        guard canUseApple else{return}
        guard await memberCookie()==nil else{return}
        _=await subscriptions.collectBeforeLogin(target)
    }
    /// "Sign out and clear data" takes the cookies away without the website's own sign-out. Our server hears first that this phone is no longer
    /// theirs. Without a connection nothing is lost: the phone itself is off already.
    static func forget(_ cookies:[HTTPCookie]) async {
        let own=cookies.filter{["cs2s","cs2s_dev"].contains($0.name) && $0.domain==Site.callbackHost && $0.path=="/" && $0.isSecure && $0.isHTTPOnly}
        guard own.contains(where:{$0.name=="cs2s_dev"}),let header=HTTPCookie.requestHeaderFields(with:own)["Cookie"] else{return}
        let config=URLSessionConfiguration.ephemeral
        config.urlCache=nil;config.urlCredentialStorage=nil
        config.httpCookieStorage=nil;config.httpShouldSetCookies=false
        config.timeoutIntervalForResource=4
        let session=URLSession(configuration:config,delegate:FirstRedirect(),delegateQueue:nil)
        defer{session.invalidateAndCancel()}
        var request=URLRequest(url:Site.memberRoot.appendingPathComponent("api/upgrade/notify-device"),cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:4)
        request.httpMethod="POST"
        request.setValue(header,forHTTPHeaderField:"Cookie")
        request.setValue("https://"+Site.callbackHost,forHTTPHeaderField:"Origin")
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.httpBody=Data(#"{"remove":true}"#.utf8)
        _=try? await session.data(for:request)
    }
}
