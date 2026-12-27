import Foundation

// Everything about buying that can be decided without StoreKit. Tests/Checks.swift runs these rules on the build machine.

/// What the page that asked for a purchase is told. web/tour/app.js knows these six words: never change one here alone.
enum PurchaseState:String,CaseIterable {
    case checking, confirm, opening, pending, cancelled, failed
    /// What a page hears that asks while the app is busy. Nothing when it is not: then the end has been told already.
    static func now(busy:Bool,stage:PurchaseState?)->PurchaseState? {busy ? (stage ?? .checking):nil}
    /// Does a plan still on its way belong to who is here now? `session`: the member session of this phone. A Whop member is another
    /// person, and that session is never replaced by an Apple one unasked.
    static func stillExpected(session:String?)->Bool {session?.hasPrefix("apple.") ?? true}
}

/// The two plans sold through Apple, in the order and with the names of the tour's plan step.
enum AccessPlan:String,CaseIterable {
    case monthly, yearly
    var product:String {"com.propsgrader.ios.pro."+rawValue}
    var label:String {self == .monthly ? "Monthly":"Yearly"}
    var term:String {self == .monthly ? "month":"year"}
    init?(product:String) {
        guard let plan=Self.allCases.first(where:{$0.product==product}) else{return nil}
        self=plan
    }
    /// "$19.99 a month", from the price as the App Store writes it.
    func price(_ shown:String)->String {shown+" a "+term}
    /// Length, price, renewal and how to cancel, in one place beside the button (App Review Guideline 3.1.2).
    func terms(_ shown:String)->String {
        price(shown)+", charged to your Apple Account when you confirm. Renews every "+term
            + " until you cancel. Cancel in Settings, your name, Subscriptions, at least 24 hours before it renews."
    }
    /// A year's price spread over its months, in the price's own currency. Rounded up, so it never says less than what is paid.
    static func perMonth(ofYear price:Decimal,style:Decimal.FormatStyle.Currency)->String? {
        guard price>0 else{return nil}
        return (price/12).formatted(style.rounded(rule:.up))
    }
}

/// Where a fault leads. Every one has a way on that is right beside its words.
enum WayOn {case again, reload, restore, manage, close, board}

enum AccessIssue:Error,Equatable {
    case interrupted, conflict, unavailable, verification, missing, pending, delivery, disabled, unreachable
    case offline, notAllowed, notSold, billing, restoring, restoreClosed, refused(Int)
    /// Over without a word about a purchase. The person closed it, or it was turned down: Apple answers both alike, so the words fit both.
    /// Our own sheet shows them. The page hears "cancelled" and has the same sentence itself.
    case closed
    /// The phone's record names a plan, and Apple's answer to our server a moment ago was that none runs for it: ended, refunded or not paid.
    case ended
    /// Apple was asked to sell and has not answered. Nobody knows yet whether it did, so the words don't either.
    case unanswered

    /// Plain words. "Nothing was bought" only where the app knows it: the fault came before Apple's payment sheet, and this person has not been
    /// to that sheet before (`sent`), because Apple can sell a plan after its sheet has closed. Everything else says what is known: no payment
    /// is confirmed yet. `paid`: Apple has confirmed the plan, only the board is still missing.
    func words(paid:Bool,sent:Bool=false)->String {
        if paid && self == .conflict {
            return "You’re subscribed, but another membership is signed in on this phone. Sign out first, then tap Restore purchases. That never charges you."
        }
        if paid && self != .pending && self != .ended {
            return "You’re subscribed, but your board didn’t open yet. Opening it again never charges you."
        }
        let none=sent ? "":" Nothing was bought."
        switch self {
        // Before Apple's sheet: the plans did not load, our server is asked right before the sheet, and so is the plan this account has.
        case .unavailable:return "Apple’s plans didn’t load. Check your connection, then try again."+none
        case .disabled:return "New Apple subscriptions are paused right now. Please try again later."+none
        case .unreachable:return "Prop Grader didn’t answer. Check your connection, then try again."+none
        case .billing:return "Apple is still trying to take your last payment. Check your payment method with Apple."+(sent ? "":" Nothing new was bought.")
        // Also for Restore, and for a plan Apple approved after a Whop member signed in here.
        case .conflict:return "Another membership is signed in on this phone. Sign out first, then subscribe, or tap Restore if you already paid."
        // Apple's own answers to a purchase, and what comes after them.
        case .notAllowed:return "This iPhone doesn’t allow purchases. Check Screen Time in Settings, then try again, or tap Restore if you already paid."
        case .notSold:return "This plan isn’t available in your App Store right now. Tap Restore if you already paid."
        case .refused(let code):return "Apple hasn’t confirmed a payment (code \(code)). You can try again, or tap Restore if you already paid."
        case .offline:return "The connection to Apple dropped. Apple hasn’t confirmed a payment. You can try again, or tap Restore if you already paid."
        case .interrupted:return "This stopped because your session changed. You can try again, or tap Restore if you already paid."
        case .closed:return "Apple hasn’t confirmed a payment. You can try again, or tap Restore if you already paid."
        case .ended:return "Apple reports no running Prop Grader plan for this purchase. Check it with Apple, or subscribe again."
        case .unanswered:return "Apple hasn’t answered yet, so we can’t tell if you were charged. Tap Restore to check. Restoring never charges you."
        case .pending:return "Waiting for approval. Your board opens here once Apple confirms it. Nothing is charged before that."
        case .verification,.delivery:return "Apple took the order, but its record couldn’t be checked. Tap Restore purchases. That never charges you."
        case .missing:return "Apple shows no active Prop Grader plan for this Apple Account. Restoring never charges you."
        case .restoreClosed:return "Restore was canceled. Tap Restore to check your Apple subscription again. Restoring never charges you."
        case .restoring:return "Apple didn’t share your purchases. Check your connection and your Apple Account, then try again. Restoring never charges you."
        }
    }
    func wayOn(paid:Bool)->WayOn {
        if paid && ![.pending,.conflict,.ended].contains(self){return .board}
        switch self {
        case .unavailable:return .reload
        case .billing,.ended:return .manage
        case .conflict:return .close
        case .pending,.verification,.delivery,.restoring,.restoreClosed,.unanswered:return .restore
        default:return .again
        }
    }
    /// The state the page hears about this fault.
    func state(paid:Bool)->PurchaseState {
        switch self {
        case .pending:return .pending
        case .closed:return paid ? .failed:.cancelled
        default:return .failed
        }
    }
}

/// The two pieces of JavaScript of a direct purchase. Neither ever carries a transaction, a cookie or an account.
enum PurchasePage {
    /// Runs before the page's own scripts: this copy of the app goes straight from the page to Apple's payment sheet.
    static let flag="if (window === window.top && ["+Site.hosts.sorted().map{"'https://"+$0+"'"}.joined(separator:",")
        + "].includes(location.origin)) { window.pgDirect = 1; window.pgPurchaseAck = 1; }"
    /// A page may decline a stale request before checkout even if its URL did
    /// not change. Old listeners return undefined and still acknowledge it.
    /// A missing listener is different and allows the native plans fallback.
    static let tell="""
        if (typeof window.pgPurchase !== 'function') return null;
        const m={state:state,text:text};
        if (typeof attempt === 'string' && attempt) m.attempt=attempt;
        return window.pgPurchase(m) !== false;
        """
}
