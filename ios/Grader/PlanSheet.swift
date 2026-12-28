import SwiftUI
import StoreKit

/// Behind the plans: the tour's deep blue, coming down from the top into the app's own dark.
private struct Glow:View {
    var body:some View {
        ZStack {
            Ink.base
            LinearGradient(stops:[.init(color:Color(red:0.10,green:0.27,blue:0.47),location:0),
                                  .init(color:Color(red:0.07,green:0.16,blue:0.27),location:0.28),
                                  .init(color:Ink.base,location:0.62)],startPoint:.top,endPoint:.bottom)
        }.ignoresSafeArea()
    }
}

/// The moment after paying, from Apple's confirmation until the board is there.
struct OpeningBoard:View {
    @Environment(\.accessibilityReduceMotion) private var still
    @State private var arrived=false
    var body:some View {
        ZStack {
            Glow()
            VStack(spacing:14) {
                Image(systemName:"checkmark.circle.fill").font(.system(size:66,weight:.semibold))
                    .foregroundStyle(Ink.base,Ink.blue)
                    .shadow(color:Ink.blue.opacity(0.55),radius:26)
                    .scaleEffect(arrived || still ? 1:0.6)
                    .accessibilityHidden(true)
                Text("You’re in.").font(.largeTitle.weight(.heavy)).tracking(-0.9)
                HStack(spacing:10) {
                    ProgressView().tint(Ink.blue)
                    Text("Opening your board").font(.headline).foregroundStyle(Ink.muted)
                }
            }
            .foregroundStyle(.white)
            .padding(30)
            .accessibilityElement(children:.combine)
        }
        .onAppear{withAnimation(.spring(duration:0.45,bounce:0.4)){arrived=true}}
    }
}

/// Our own purchase screen: for Restore, and whenever the page cannot go straight to Apple's payment sheet.
/// The same plans in the same order and words as the tour's last step. The button never scrolls away.
struct SubscriptionSheet:View {
    @ObservedObject var access:SubscriptionAccess
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var type
    private static let good=Color(red:0.12,green:0.91,blue:0.51)
    private var item:Product? {access.products.first{$0.id==access.plan.product}}
    /// Paid, and only the board is missing.
    private var paid:Bool {access.purchased && access.issue != nil}
    /// Apple still tries to take an earlier payment: nothing is on sale until that is settled.
    private var due:Bool {access.issue == .billing && !paid}
    private var recovering:Bool {access.needsRestore}
    private var waiting:Bool {access.issue == .pending && !paid}
    /// Apple was asked to sell and has not answered: everything works again but buying.
    private var unsure:Bool {access.unanswered && !paid && !waiting && !due}
    private var shown:AccessIssue? {access.issue ?? (unsure ? AccessIssue.unanswered:nil)}
    private var heading:String {
        if paid {return "You’re subscribed."}
        if waiting || unsure {return "Waiting for Apple."}
        if due {return "Your payment is due."}
        return recovering ? "Restore your access.":"Get today’s board."
    }

    var body:some View {
        NavigationStack {
            Group {
                if access.purchased && access.issue==nil {OpeningBoard()} else {offer}
            }
            .navigationTitle("Prop Grader Pro").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement:.cancellationAction){
                    Button("Close"){dismiss()}.disabled(access.stage == .confirm && !access.unlocked)          // never locked behind our own checking
                }
            }
        }
        .tint(Ink.blue)
        .interactiveDismissDisabled(access.stage == .confirm && !access.unlocked)
        .task {await access.start()}
        .onChange(of:shown){_,issue in
            if let issue {UIAccessibility.post(notification:.announcement,argument:access.words(issue))}
        }
    }

    private var offer:some View {
        ScrollView {
            // The purchase notice adds a row to the fixed bar. Keep Manage
            // above it on a standard iPhone, with full-size controls and text.
            // Larger type keeps the original spacing and can always scroll.
            VStack(alignment:.leading,spacing:shown == nil || type.isAccessibilitySize ? 16 : 12) {
                Text(heading)
                    .font(.largeTitle.weight(.heavy)).tracking(-0.9)
                    .accessibilityAddTraits(.isHeader)
                if paid {
                    Text("Your plan through Apple is active. One more tap opens your board.")
                        .font(.body).foregroundStyle(.white)
                } else if due {
                    Text("Update your payment method with Apple. Then tap Restore purchases to open your board.")
                        .font(.body).foregroundStyle(.white)
                } else if waiting {
                    Text("Your "+access.plan.label.lowercased()+" plan needs approval. You can close this screen or check an approved purchase without paying again.")
                        .font(.body).foregroundStyle(.white)
                    Button{Task{await access.checkApproval(reviewPlans:true)}} label:{
                        Text("Request declined? Review plans").font(.footnote.weight(.semibold))
                            .frame(minHeight:44).contentShape(Rectangle())
                    }.disabled(working)
                } else if unsure {
                    Text("You can close this screen. Your board opens by itself once Apple confirms your plan.")
                        .font(.body).foregroundStyle(.white)
                } else if recovering {
                    Text("Check the Apple Account that purchased Prop Grader. You can restore your plan without paying again.")
                        .font(.body).foregroundStyle(.white)
                } else {
                    // With very large type the plans and their terms come first: they are what the button under them is about.
                    if type.isAccessibilitySize {plans;terms;gains} else {gains;plans.padding(.top,2)}
                    Text("Subscribe with Apple. No Whop account needed. 1Time Esports plays are separate.")
                        .font(.footnote).foregroundStyle(.white)
                    Text("Already a Whop member? Close this screen and sign in to avoid paying twice.")
                        .font(.footnote).foregroundStyle(Ink.muted)
                }
                if !due {
                    Button{access.manage()} label:{
                        Text("Manage Apple subscription").font(.footnote.weight(.semibold))
                            .frame(minHeight:44).contentShape(Rectangle())
                    }.disabled(!access.unlocked)
                }
            }
            .frame(maxWidth:.infinity,alignment:.leading)
            .padding(.horizontal,22).padding(.top,8).padding(.bottom,12)
        }
        .safeAreaInset(edge:.bottom,spacing:0){bar}
        .background{Glow()}
    }
    private var gains:some View {
        VStack(alignment:.leading,spacing:8) {
            gain("Grades with our projection and chance")
            gain("The same line on other apps")
            gain("Ask Genie why")
            gain("Auto-build slips")
        }
    }
    private var plans:some View {
        VStack(spacing:10) {
            ForEach(access.products,id:\.id){product in
                if let plan=AccessPlan(product:product.id){row(product,plan)}
            }
        }
    }
    private func gain(_ words:String)->some View {
        HStack(alignment:.firstTextBaseline,spacing:10) {
            Image(systemName:"checkmark").font(.footnote.weight(.heavy)).foregroundStyle(Self.good).accessibilityHidden(true)
            Text(words).font(.subheadline.weight(.medium)).foregroundStyle(.white)
        }
    }

    private func row(_ product:Product,_ plan:AccessPlan)->some View {
        let active=plan==access.plan
        let price=plan.price(product.displayPrice)
        let spread=plan == .yearly ? AccessPlan.perMonth(ofYear:product.price,style:product.priceFormatStyle).map{"Comes to "+$0+" a month"}:nil
        return Button {
            access.plan=plan
        } label:{
            VStack(alignment:.leading,spacing:4) {
                ViewThatFits(in:.horizontal) {
                    HStack(spacing:12){name(plan,active);Spacer(minLength:8);tag(price,active)}
                    VStack(alignment:.leading,spacing:8){name(plan,active);tag(price,active)}
                }
                if let spread {
                    Text(spread).font(.footnote).foregroundStyle(Ink.muted).padding(.leading,34)
                }
            }
            .frame(maxWidth:.infinity,minHeight:40,alignment:.leading)
            .padding(.horizontal,14).padding(.vertical,10)
            .background(active ? Ink.blue.opacity(0.16):Ink.surface.opacity(0.85),in:RoundedRectangle(cornerRadius:18))
            .overlay(RoundedRectangle(cornerRadius:18).stroke(active ? Ink.blue:Color.white.opacity(0.13),lineWidth:active ? 1.5:1))
            .contentShape(RoundedRectangle(cornerRadius:18))
        }
        .buttonStyle(.plain)
        .disabled(access.busy)
        .accessibilityLabel([plan.label,price,spread].compactMap{$0}.joined(separator:", "))
        .accessibilityAddTraits(active ? .isSelected:[])
    }
    private func name(_ plan:AccessPlan,_ active:Bool)->some View {
        HStack(spacing:12) {
            Image(systemName:active ? "checkmark.circle.fill":"circle").font(.title3)
                .foregroundStyle(active ? Ink.blue:Ink.muted).frame(minWidth:22)
            Text(plan.label).font(.headline).foregroundStyle(.white)
        }.fixedSize()
    }
    /// The chosen price sits in a white tag, like the one on the tour's line.
    private func tag(_ price:String,_ active:Bool)->some View {
        Text(price).font(.headline.weight(.heavy)).monospacedDigit()
            .foregroundStyle(active ? Ink.base:.white)
            .padding(.horizontal,active ? 11:0).padding(.vertical,6)
            .background(active ? Color.white:.clear,in:RoundedRectangle(cornerRadius:9))
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal:false,vertical:true)
    }

    // ---- what never scrolls away: the fault with its way on, the button, the price terms, Restore, Terms and Privacy
    private var bar:some View {
        VStack(spacing:8) {
            if let shown {fault(shown)}
            Button{act()} label:{
                HStack(spacing:10) {
                    if working {ProgressView().tint(Ink.base)}
                    Text(caption).font(.headline).multilineTextAlignment(.center)
                }
                .foregroundStyle(Ink.base)
                .padding(.horizontal,14).padding(.vertical,8)
                .frame(maxWidth:.infinity,minHeight:52)
                .background(LinearGradient(colors:[Color(red:0.51,green:0.79,blue:1),Color(red:0.29,green:0.66,blue:1)],startPoint:.top,endPoint:.bottom),
                            in:RoundedRectangle(cornerRadius:16))
                .shadow(color:Color(red:0.2,green:0.55,blue:1).opacity(0.28),radius:14,y:6)
                .contentShape(RoundedRectangle(cornerRadius:16))
            }
            .buttonStyle(.plain).disabled(working)
            if !type.isAccessibilitySize && !paid && !due && !recovering {terms.multilineTextAlignment(.center)}
            ViewThatFits(in:.horizontal) {
                HStack(spacing:24){links}
                VStack(spacing:0){links}
            }.dynamicTypeSize(...DynamicTypeSize.xLarge)          // in one row beside each other; held down, a word is shown large
        }
        .dynamicTypeSize(...DynamicTypeSize.accessibility1)
        .frame(maxWidth:.infinity)
        .padding(.horizontal,20).padding(.top,12)
        .background(Ink.base)
        .overlay(alignment:.top){Rectangle().fill(Color.white.opacity(0.10)).frame(height:1)}
    }
    @ViewBuilder private var terms:some View {
        if let item {
            Text(access.plan.terms(item.displayPrice)).font(.caption).foregroundStyle(Ink.muted)
                .fixedSize(horizontal:false,vertical:true)
        }
    }
    @ViewBuilder private var links:some View {
        if !recovering {
            Button{Task{await access.restore()}} label:{small("Restore purchases")}
                .disabled(access.busy || access.loadingPlans)
        }
        Link(destination:URL(string:"https://www.apple.com/legal/internet-services/itunes/dev/stdeula/")!){small("Terms of Use")}
        Link(destination:Site.publicRoot.appendingPathComponent("privacy")){small("Privacy")}
    }
    private func small(_ words:String)->some View {
        Text(words).font(.footnote.weight(.medium)).fixedSize().frame(minHeight:44).contentShape(Rectangle())
            .accessibilityShowsLargeContentViewer{Text(words)}
    }
    private func fault(_ issue:AccessIssue)->some View {
        VStack(alignment:.leading,spacing:0) {
            HStack(alignment:.firstTextBaseline,spacing:9) {
                Image(systemName:issue == .pending || issue == .unanswered ? "clock.fill":(issue == .closed ? "info.circle.fill":"exclamationmark.circle.fill"))
                    .foregroundStyle([.pending,.closed,.unanswered].contains(issue) ? Ink.blue:Ink.orange).accessibilityHidden(true)
                Text(access.words(issue)).font(.footnote.weight(.medium)).foregroundStyle(.white)
                    .fixedSize(horizontal:false,vertical:true)
            }
            switch issue.wayOn(paid:access.purchased) {
            case .manage:
                if !due {                                   // a payment that is due has the big button for it
                    ViewThatFits(in:.horizontal) {
                        HStack(spacing:0){byApple;support}
                        VStack(alignment:.leading,spacing:0){byApple;support}
                    }
                }
            case .close:way("Go back and sign out"){dismiss()}
            case .restore,.again,.reload,.board:EmptyView()          // the button right under it
            }
        }
        .frame(maxWidth:.infinity,alignment:.leading)
        .accessibilityElement(children:.contain)
    }
    private var byApple:some View {way("Open my Apple subscription"){access.manage()}}
    private var support:some View {way("Support"){UIApplication.shared.open(Site.publicRoot.appendingPathComponent("contact"))}}
    private func way(_ words:String,_ go:@escaping ()->Void)->some View {
        Button(action:go){
            Text(words).font(.footnote.weight(.bold)).frame(minHeight:44).contentShape(Rectangle())
        }.disabled(!access.unlocked).padding(.leading,26)
    }
    private var working:Bool {!access.unlocked || access.loadingPlans || access.checkingApproval}
    private var caption:String {
        if !access.unlocked {return access.stage == .confirm ? "Confirm with Apple":"Checking"}
        if access.loadingPlans {return "Loading plans"}
        if access.checkingApproval {return "Checking approval"}
        if paid {return "Open my board"}
        if waiting {return "Check approval"}
        if recovering {return "Restore purchases"}
        if due {return "Open my Apple subscription"}
        guard let item else{return "Load the plans again"}
        return "Subscribe for "+access.plan.price(item.displayPrice)
    }
    private func act() {
        // Capture the purpose of this tap before an asynchronous status change.
        if waiting {Task{await access.checkApproval()}}
        else if paid || recovering {Task{await access.restore()}}
        else if due {access.manage()}
        else if item==nil {Task{await access.load()}}
        else {Task{await access.buy()}}
    }
}
