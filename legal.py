"""legal-1210 (launch blocker: no Privacy Policy or Terms of Service on the public site). Three static, server-rendered public
pages - /terms, /privacy and /contact - served the same on https://propsgrader.com and https://cs2-scout.onrender.com, before
the signed-out landing gate (like /reviews and /record). They are compliance pages, so they are always on: no flag, and they
do not depend on SCOUT_SEO (seo.py only adds them to the sitemap and lets the canonical host index them).

Facts the privacy page states were checked in the code on 2026-12-10: Whop sign-in asks for scope "openid profile"
(whop_auth.py) and the session cookie (cs2s) keeps the Whop user id, display name and membership check for 180 days after Whop's
last yes (7 days with SCOUT_STAY_SIGNED_IN=0; the policy prints the number in use), renewed while the member uses the site
(server.py); cs2s_home holds only 1, 2 or 0 on propsgrader.com, so that it can bring a member to their board (SCOUT_FIND_SIGNIN);
the other cookies are cs2s_pkce and the reviews return-page cookie (15 minutes,
sign-in only) and scout_design (90 days, only when a member switches the design); alert delivery is opt-in Whop push keyed by
the Whop user id (workspace_alerts.py: no email, phone or webhook); reviews and review photos are public and photos are
re-encoded with all metadata dropped (reviews.py); no member page carries an analytics or advertising script; since 2026-12-18
the public pages (home, sport pages, /reviews, /terms, /privacy, /contact) carry the Whop Pixel (landing_v3.WHOP_PIXEL, flag SCOUT_WHOP_PIXEL, skipped for Global Privacy Control /
Do Not Track) and the optional Google / Bing site-verification meta tags (seo.VERIFY_ENV); the only hosts a browser loads from are Google Fonts and, in the
classic / sports views and the POTD tab, ESPN's image host a.espncdn.com (web/sports/table.js, web/upgrade.js,
web/upgrade-potd.js); v3 card pictures (HLTV, ESPN, PrizePicks) are fetched by the server and served from /img (img_cache.py).
The contact page has a public email address and separates App Store purchases from Whop orders.
Since 2026-12-23 one page of ours, /pay (pay.py), shows Whop's own payment form: frames and one script from cdn.whop.com, and nothing a
buyer types there reaches this server. The plan buttons lead there, so in a browser the form loads the Whop Pixel too, with the visitor
id the button carries over (never in the app, never with Global Privacy Control / Do Not Track). With SCOUT_PAY=0 there is no such page and with
SCOUT_APP_TOUR=0 the iPhone app keeps no note of the sign-in, so the policy names each only while it is on; both off = the text and
date of before.
Since 2026-12-22 the offer page (/start, start_v2.py) counts its own page views and button taps (landing_funnel.py): daily
totals per page variant, ad angle, event and button, with no IP address, user agent, cookie, referrer or per-visit row, and
nothing counted for Global Privacy Control / Do Not Track (checked in the page and again on the server).

Since 2026-12-24, only while GEMINI_API_KEY is set and SCOUT_GENIE_AI is on, the question a member types on a prop card goes to Google's
Gemini service if that member allowed it (genie_ai.py: the question and our own fixed text, nothing about the member or the line), and the
policy says so. Since 2026-12-25 the same holds for a request typed in the board's search or in Auto-build and a question about the slip, when our
own rules cannot read it: the typed words only, never the slip.

The iPhone welcome and the three help pages on the member host use the same legal text without the pixel.
Android opens these links in the user's browser. Cache the presentation, never an arbitrary Host or User-Agent.
Display only: nothing here is read by the grader, stakes, forecasts or settlement."""
import html
import threading

UPDATED = "December 26, 2026"                           # Terms
PRIVACY_UPDATED = "December 29, 2026"
UPDATED_BEFORE = "December 22, 2026"                    # while neither the pay page nor the app's own first screens are switched on
WHOP_STORE = "https://whop.com/1timeesports/"
PATHS = ("/terms", "/privacy", "/contact")

_CACHE = {}
_LOCK = threading.Lock()

CSS = (":root{color-scheme:dark;font-family:Arial,Helvetica,sans-serif;background:#0c1016;color:#eef3fb}*{box-sizing:border-box}"
       "body{margin:0}main{max-width:820px;margin:auto;padding:36px 24px 56px}a{color:#8bb8ff}"
       "header{display:flex;align-items:center;justify-content:space-between;gap:12px 20px;flex-wrap:wrap}"
       "header a{text-decoration:none;font-weight:700;min-height:44px;display:inline-flex;align-items:center;gap:.3em}"
       "header b{letter-spacing:.12em}header nav{display:flex;gap:4px 18px;flex-wrap:wrap}"
       "h1{font-size:clamp(32px,5vw,52px);letter-spacing:-.04em;line-height:1.08;margin:44px 0 8px}"
       "h2{font-size:20px;margin:34px 0 8px}p,li{color:#c3cede;line-height:1.65}ul{padding-left:22px}"
       ".upd{color:#8d9bb0;font-size:14px;margin:0 0 24px}.box{border:1px solid #2a3c55;border-left:4px solid #2471ed;"
       "background:#121b28;border-radius:7px;padding:14px 18px;margin:20px 0}"
       "footer{margin-top:48px;border-top:1px solid #29313d;padding-top:20px;color:#a8b5c8;font-size:13px}"
       "footer nav{display:flex;gap:4px 18px;flex-wrap:wrap;margin-bottom:10px}footer a{min-height:44px;display:inline-flex;align-items:center}footer p a{margin:-11px 0}"
       "a:focus-visible{outline:3px solid #8bb8ff;outline-offset:3px}"
       "a.skip{position:absolute;left:-9999px;top:8px;background:#2471ed;color:#fff;padding:12px 16px;border-radius:7px;z-index:9}"
       "a.skip:focus{left:16px}@media(max-width:640px){main{padding:24px 16px 48px}h1{margin-top:32px}}")

PLAY_NOTICE = ('18+ only (21+ where local law requires). Gambling problem? Call '
               '<a href="tel:18004262537">1-800-GAMBLER</a>.')
AGE_LINE = 'Not affiliated with PrizePicks or Underdog. ' + PLAY_NOTICE

SUPPORT_EMAIL = "1time@1timeesports.com"            # the owner's public support address; the line appears with it (Apple asks for a way to reach us without Whop)
CONTACT_HTML = ((f'<p>Email us at <a href="mailto:{SUPPORT_EMAIL}">{SUPPORT_EMAIL}</a>.</p>' if SUPPORT_EMAIL else "") +
                '<p>Prop Grader is made by 1Time Esports: <a href="https://1timeesports.com/" rel="noopener">1timeesports.com</a>.</p>'
                f'<p>Prop Grader is sold through Whop. To reach us about your account, billing, a review or your data, message '
                f'1Time Esports through Whop: open your Whop account, or the <a href="{WHOP_STORE}" rel="noopener">1Time Esports '
                f'store on Whop</a>, and send us a message there. Billing questions can also go to Whop support from your Whop '
                f'account.</p>')

TERMS = [
    ("Who we are", [
        "Prop Grader is a service of 1Time Esports, available at propsgrader.com and cs2-scout.onrender.com. These terms apply "
        "to everyone who visits or uses Prop Grader. By using it, you agree to them. If you do not agree, do not use Prop Grader."]),
    ("Information only, not betting advice", [
        "Prop Grader gives information and analysis: model estimates, letter grades, Lean Over / Lean Under reads, projections, "
        "past results and the reasons behind them. A model estimate is a chance, not a certainty.",
        "Nothing on Prop Grader is betting, financial or professional advice, and nothing is a promise of any outcome, result or "
        "profit. Past results do not guarantee future results. Units shown on the site are simulated. Every entry, pick or bet "
        "you make is your own decision and your own responsibility."]),
    ("Age and local law", [
        "You must be at least 18 years old to use Prop Grader, or 21 where local law requires it. You are responsible for knowing "
        "and following the laws where you live, including whether daily fantasy, pick'em contests or sports betting are legal "
        "for you there."]),
    ("No affiliation", [
        "Prop Grader is independent. It is not affiliated with or endorsed by PrizePicks, Underdog or any sportsbook, DFS or "
        "pick'em app, and it does not take bets or entries. Their names and marks belong to their owners and are used only to "
        "identify the lines shown. When you follow a link to one of those apps, its own terms apply."]),
    ("Subscriptions and billing", [
        "Memberships are sold and billed by Whop. Whop's checkout shows the price, the billing period and the final terms before "
        "you pay. Memberships renew automatically at the end of each billing period until you cancel.",
        "You can cancel at any time from your Whop account; cancelling stops future renewals. Refunds follow the terms shown at "
        "Whop checkout. We never see or store your card details."]),
    ("Your account", [
        "You sign in with your Whop account. Keep it to yourself: one membership is for one person. You are responsible for "
        "activity on your account."]),
    ("Acceptable use", [
        "Do not resell, redistribute, republish or share Prop Grader's grades, data or content, in whole or in part, without our "
        "written permission. Do not share your account or sign-in with anyone else. Do not scrape, crawl or copy the site with "
        "bots or other automated tools, and do not try to get around sign-in, membership checks or other limits, or disrupt the "
        "service.",
        "We can suspend or end access for anyone who breaks these terms."]),
    ("Reviews and content you post", [
        "Reviews, ratings and photos you post are shown publicly on Prop Grader (for example on the Reviews page and the home "
        "page) with the display name on the review. By posting, you allow 1Time Esports to host, show and share that content "
        "in connection with Prop Grader. Post only your own honest experience and only photos you have the right to share, and "
        "leave out personal information. We remove reviews that are spam, abuse or contain personal information. You can edit "
        "or delete your review at any time."]),
    ("Our content", [
        "The site, its software, grades, text and design belong to 1Time Esports. Your membership gives you a personal, "
        "non-transferable right to use them for your own use while your membership is active."]),
    ("Service provided as is", [
        "Prop Grader is provided \"as is\" and \"as available\". Lines, stats and results come from outside sources and can be "
        "delayed, changed or wrong, and the service can be interrupted. We make no warranties of any kind, express or implied, "
        "including accuracy, fitness for a particular purpose or uninterrupted service, to the fullest extent the law allows."]),
    ("Limitation of liability", [
        "To the fullest extent the law allows, 1Time Esports and the people who run Prop Grader are not liable for any loss or "
        "damage from using or relying on Prop Grader, including money lost on entries, picks or bets, lost profits, or "
        "indirect, incidental or consequential damages. Some places do not allow these limits; where that is so, they apply only "
        "as far as the law there allows."]),
    ("Changes to these terms", [
        "We can update these terms. The date at the top shows the latest version. Continuing to use Prop Grader after a change "
        "means you accept the updated terms."]),
    ("Play responsibly", [
        "Only play what you can afford to lose. If gambling stops being fun or you feel you cannot stop, call "
        "<a href=\"tel:18004262537\">1-800-GAMBLER</a> for free, confidential help."]),
]

PRIVACY = [
    ("Who we are", [
        "This policy explains what Prop Grader (a service of 1Time Esports, at propsgrader.com and cs2-scout.onrender.com) "
        "collects about you, how it is used and the choices you have."]),
    ("What we collect", [
        "<b>Whop sign-in.</b> When you sign in with Whop, we ask Whop only for your basic profile: your Whop user id and "
        "username or display name. We do not read or keep your email address. "
        "We also check with Whop whether your membership is active.",
        "<b>Prop Grader on Android.</b> Your browser handles Whop sign-in. The app uses the profile and membership check "
        "described above and a cookie to keep you signed in. The app can check Google Play for existing Prop Grader "
        "subscriptions when you are signed out or using a Play subscription. To verify a purchase, the app sends the "
        "product ID and purchase token to our service. Line Lab works offline. Numbers you enter stay on your device.",
        "<b>Demo access.</b> A demo workspace uses a random device cookie for up to 30 days after each sign-in. "
        "Your demo session lasts up to 12 hours. Private picks, settings and questions stay separate from paid accounts. "
        "Use Delete account while signed in to the demo to remove that workspace. This does not change your membership.",
        "<b>Payments.</b> Checkout and billing are run by Whop. On our pay page you type into Whop's own payment form, and what "
        "you type goes straight to Whop and the payment companies it uses, not through our servers. We never receive or store "
        "your card or bank details. So that you are not offered the form twice by mistake, your browser tab remembers for up to "
        "an hour when you used it and whether you paid, nothing else. "
        "If an affiliate's link or a page on Whop brought you here, a cookie remembers that for up to 60 days, and the plan "
        "buttons then open Whop's own checkout, so that the affiliate is credited for your purchase.",
        "<b>What you save.</b> Picks and slips you track, watchlists, alerts and your settings, stored with your Whop user id. "
        "If you turn on alert notifications, they are sent to your Whop account through Whop; we keep only your Whop user id for "
        "that, never a phone number or email address.",
        "<b>Reviews and photos.</b> Reviews, ratings and photos you post, with the display name on the review. Photos are "
        "re-encoded on upload and all metadata (including location data) is removed.",
        "<b>Cookies and local storage.</b> A sign-in cookie that keeps you signed in (each visit renews it for up to {days} days); "
        "one on propsgrader.com that remembers for up to 180 days that a sign-in was started there, without your name, so that we can bring you to your board; "
        "two short-lived cookies (15 minutes) used only during Whop sign-in, to secure it and to bring you back to the page you "
        "came from; and, only if you switch the site's design, a cookie that remembers that choice for 90 days. Your browser's "
        "local storage keeps display choices such as the theme. Our iPhone app also keeps, on that phone only, that the sign-in "
        "was used there and on which day, without a name or an email address, so that it opens on the sign-in screen the next "
        "time. We set no advertising or analytics cookies of our own; the Whop "
        "Pixel on our public pages (see Trackers and third parties) can store an identifier in your browser.",
        "<b>Server logs.</b> Like most websites, our hosting provider keeps standard request logs (such as IP address, browser "
        "type, the page requested and the time) used for security and fixing problems."]),
    ("Trackers and third parties", [
        "<b>Whop Pixel.</b> Our public pages (the home page visitors see before signing in and offer links to it, the sport "
        "pages, Reviews, Terms, Privacy and Contact) "
        "load the Whop Pixel, a script from Whop, the company that handles our sign-in and billing. It tells Whop that the "
        "page was viewed and lets Whop connect a later purchase to the ad that brought the visitor, so we can measure our "
        "ads; for that it adds a visitor identifier to the Join links that open Whop's checkout or our pay page. Whop receives your IP address, browser details and the page address, and the script can store an identifier "
        "in your browser. It is not loaded when your browser sends a Global Privacy Control or Do Not Track signal, and the "
        "member pages (the board, cards, slips and your account) never load it. The Terms, Privacy and Contact pages "
        "on cs2-scout.onrender.com also skip the pixel. Prop Grader runs no other advertising "
        "trackers and no third-party analytics scripts. Our offer page counts page views and button taps as anonymous daily "
        "totals: no IP address, cookie or per-visit record is saved, and nothing is counted when your browser sends a Global "
        "Privacy Control or Do Not Track signal.",
        "<b>Whop's payment form.</b> Our pay page loads Whop's payment form from Whop (cdn.whop.com) and from the payment and "
        "security companies Whop uses. They receive your IP address and browser details, and can store data in your browser, for "
        "example to remember you for a faster checkout. With the form we tell Whop whether you came from our site or our app, and "
        "the ad tags in the page's address if there are any. No other page of ours loads this form. In a browser the pay page also loads "
        "the Whop Pixel described above; inside our iPhone app, or with a Global Privacy Control or Do Not Track signal, it does not.",
        "The home page can carry Google and Bing "
        "site-verification tags, which only prove we own the site and do not track visitors. Some pages load fonts from Google "
        "Fonts, and some NBA and NFL views load player photos and team logos from ESPN's image server (a.espncdn.com); those "
        "services receive your IP address when your browser fetches the files. Other player photos and team logos are served "
        "from our own address."]),
    ("How we use it", [
        "To sign you in and check your membership, to run the features you use (such as tracked picks, slips, alerts and "
        "prompts based on your tracked results), to show reviews, to keep the service secure and to fix problems."]),
    ("Sharing", [
        "We do not sell your personal information. Apart from the Whop Pixel on our public pages described above, we do not share "
        "it for advertising. We share it only with the services that "
        "run Prop Grader for us (Whop for sign-in, billing and ad measurement, and our hosting provider), when the law requires it, or to "
        "protect the service and its members. Reviews you post are public by design."]),
    ("How long we keep it", [
        "We keep account data for as long as you use Prop Grader and as needed to run the service. A review stays until you "
        "delete it or we remove it. Server logs are kept by our hosting provider for a limited time."]),
    ("Your choices", [
        '<b>Delete a review without deleting your account.</b> Open <a href="/reviews">Reviews</a>, sign in with the Whop '
        "account you used to post, choose <b>Delete my review</b> and confirm. This removes the review text, rating and "
        "attached photos from Reviews. Your account, picks and membership stay the same. Moderation records and publishing "
        "restrictions may remain. Older copies in backups and server logs remain until they expire.",
        "You can edit your review on the Reviews page. You can cancel your membership from your Whop "
        "account. To ask for a copy of your data, or to have your account data deleted, contact us through Whop (see "
        "Contact below)."]),
    ("Children", [
        "Prop Grader is not for anyone under 18 (or 21 where local law requires). We do not knowingly collect information from "
        "anyone under 18. If you believe a minor has used Prop Grader, contact us and we will delete the account data."]),
    ("Security", [
        "The site is served only over HTTPS, and the sign-in cookie cannot be read by page scripts. No method of storing or "
        "sending data is completely secure, but we work to protect yours."]),
    ("Changes to this policy", [
        "We can update this policy. The date at the top shows the latest version."]),
]

PAGES = {
    "/terms": ("Terms of Service", "The terms for using Prop Grader by 1Time Esports: information only, 18+, billing through Whop.", TERMS),
    "/privacy": ("Privacy Policy", "What Prop Grader by 1Time Esports collects, how it is used and your choices.", PRIVACY),
    "/contact": ("Contact", "How to contact Prop Grader by 1Time Esports.", None),
}


def handles(path):
    return path in PAGES


def footer_links():
    return '<a href="/terms">Terms</a><a href="/privacy">Privacy</a><a href="/contact">Contact</a>'


def _origin():
    try:
        import seo
        return seo.base()
    except Exception:
        return "https://propsgrader.com"


# What the policy says only while a feature is on, and what stands there while it is off.
PAY_WORDS = ("Checkout and billing are run by Whop. On our pay page you type into Whop's own payment form, and what you type goes straight "
             "to Whop and the payment companies it uses, not through our servers. We never receive or store your card or bank details. So that you "
             "are not offered the form twice by mistake, your browser tab remembers for up to an hour when you used it and whether you paid, nothing else. "
        "If an affiliate's link or a page on Whop brought you here, a cookie remembers that for up to 60 days, and the plan "
        "buttons then open Whop's own checkout, so that the affiliate is credited for your purchase.",
             "Checkout and billing happen on Whop. We never receive or store your card or bank details.")
PAY_PARAGRAPH = "<b>Whop's payment form.</b>"
PIXEL_WORDS = ("Whop's checkout or our pay page. ", "Whop's checkout. ")
HOME_WORDS = ("one on propsgrader.com that remembers for up to 180 days that a sign-in was started there, without your name, so that we can bring "
              "you to your board; ", "")
APP_WORDS = ("Our iPhone app also keeps, on that phone only, that the sign-in was used there and on which day, without a name or an email "
             "address, so that it opens on the sign-in screen the next time. ", "")


# Apple subscriptions (SCOUT_APPLE_IAP and its keys): said only while they can really be bought. Section -> (paragraph it follows, what it adds).
APPLE_ADDS = {
    "Subscriptions and billing": ("", (
        "You can also subscribe in our iPhone app through Apple. Apple shows the price and the billing period before you confirm and "
        "charges your Apple Account. The subscription renews automatically until you cancel, at least 24 hours before the period ends, in your "
        "iPhone's Settings: tap your name, then Subscriptions. Apple decides on refunds for its own purchases. A plan on Whop and a "
        "subscription through Apple are separate. Either one opens all of Prop Grader, so you never need both for it. The 1Time Esports plays come "
        "only with a plan on Whop, and the two can have different prices.",)),
    "What we collect": ("<b>Payments.</b>", (
        "<b>Apple subscriptions.</b> When you subscribe in the iPhone app, Apple handles the payment and we never see your card, your "
        "name or your Apple Account. We receive Apple's signed record of the subscription and ask Apple whether it is still running. "
        "Your sign-in cookie holds its transaction number, and what you save is stored under a code made from that number. After you sign out "
        "in the app, a cookie remembers for up to 180 days, without your name, that a subscription through Apple was used there, so that one tap opens "
        "your board again.",)),
}
# SCOUT_APPLE_TESTERS=1: purchases of Apple's test store open the product too, and the terms say what those are.
TEST_WORDS = ("In a test version of our iPhone app (TestFlight) Apple charges nothing for a subscription. It is there to try the app, its periods "
              "are shorter, and we can end it at any time.")
APPLE_NAMES = ("(Whop for sign-in, billing and ad measurement, and our hosting provider)",
               "(Whop for sign-in, billing and ad measurement, Apple for subscriptions bought in the iPhone app, and our hosting provider)")


# The Genie's question reader (genie_ai.py): said only while questions can go to Google. It follows the list of who we share with.
SHARING_END = "protect the service and its members. "
GENIE_WORDS = ("If you allow it, a question or request you type on a prop card, in the board's search, in Auto-build or about your slip can be sent to "
               "Google's Gemini service to understand it. Only the words you type are sent, not your name, email, account or slips, so leave personal "
               "details out of them. We save your answer, and you can change it where you ask. ")


# notify-1227 (notify.py): what is kept for the notifications a member switches on
ALERTS_END = "that, never a phone number or email address."
ALERTS_WHOP = ("If you turn on alert notifications, they are sent to your Whop account through Whop; we keep only your Whop user id for " + ALERTS_END)
ALERTS_BOTH = ("If you turn on notifications, they are sent to your Whop account through Whop, or to the browser you turned them on in, through that browser's own "
               "push service (Google, Mozilla, Microsoft or Apple). We keep your Whop user id for that and, for a browser, the address and keys it gives us, "
               "never a phone number or email address. A cookie marks that browser for up to 400 days, so that signing out there stops them.")
NOTIFY_WORDS = (" With it we keep which notifications you chose, your time zone, so that nights stay quiet, and which ones were sent, so that you "
                "get none twice. You can switch them off at any time in Account & tools, or with the link in a message on Whop.")


def _switches():
    """(is there a pay page, does the app keep its note): the two switches this policy depends on, beside Apple (apple_purchase.enabled)."""
    import pay
    import tour_v2
    return pay.on(), tour_v2.app_on()


def _with_apple(heading, paras, testers=False):
    after, more = APPLE_ADDS.get(heading, (None, ()))
    if testers and heading == "Subscriptions and billing":
        more = (*more, TEST_WORDS)
    if more:
        at = next((i + 1 for i, p in enumerate(paras) if after and p.startswith(after)), len(paras))
        paras = [*paras[:at], *more, *paras[at:]]
    return [p.replace(*APPLE_NAMES) for p in paras]


def _signin_words():
    """(how many days a sign-in lasts, is there a note on propsgrader.com): the sign-in's own two switches."""
    import whop_auth
    return whop_auth.member_days(), whop_auth.find_on()


# delacct-1224 (account_delete.py): only while members can do it themselves
DELETE_WORDS = ("You can delete your account data yourself: open Tools (on a phone: More, All tools), then Account, then Delete account. Without a plan, the link is on the page you see "
                "after signing in. It cannot be undone, and it does not cancel your plan. For its last page, a cookie keeps a note without your name "
                "for 15 minutes. On Android, open <b>More</b>, then <b>Android options</b>, then <b>Delete my account</b>, or "
                '<a href="https://cs2-scout.onrender.com/?account=delete">open the account deletion page</a>.')
DELETE_HELP = ("or to have your account data deleted, contact us", "or for help with deleting it, contact us")
DELETE_KEEPS = ("When you delete your account data, a code made from your account id, without your name, stays for about 200 days, so that old "
                "sign-ins stay closed. A limit we set on your sharing or reviews and other members' choice to hide you stay too, and the counts "
                "behind our daily limits are removed later. Slips you built or copied, and line problems you reported, stay without a link to "
                "you. Older copies stay in backups and server logs until they expire. Deleting your data here does not close your Whop account.")


def _named(sections, pay_on, app_on, days, home_on, *, apple_on=False, delete_on=False, testers=False, genie_on=False, notify_on=False):
    out = []
    for h, paras in sections:
        if notify_on:
            paras = [p.replace(ALERTS_WHOP, html.escape(ALERTS_BOTH + NOTIFY_WORDS, quote=False)) for p in paras]
        if delete_on and h == "Your choices":
            paras = [DELETE_WORDS, *(p.replace(*DELETE_HELP) for p in paras)]
        if delete_on and h == "How long we keep it":
            paras = [*paras, DELETE_KEEPS]
        paras = [p for p in paras if pay_on or not p.startswith(PAY_PARAGRAPH)]
        for on, words in ((pay_on, PAY_WORDS), (pay_on, PIXEL_WORDS), (app_on, APP_WORDS), (home_on, HOME_WORDS)):
            paras = paras if on else [p.replace(*words) for p in paras]
        paras = [p.replace("{days}", str(days)) for p in paras]
        if apple_on:
            paras = _with_apple(h, paras, testers)
        if genie_on:
            paras = [p.replace(SHARING_END, SHARING_END + GENIE_WORDS) for p in paras]
        out.append((h, paras))
    return out


# /contact is also the App Store support URL. Keep both purchase paths visible
# without a login, browser scripting, or a lookup of the visitor's subscription.
_SUPPORT_CSS = """
:root{color-scheme:dark;--surface:#0b0e14;--ink:#f3f7ff;--muted:#b4bfce;--line:#283342;--link:#8dd2ff;
 --panel:#141922;--sub:#1d2633;--warm:#ffb674;--glow:#1664ba19;--brand:#79c9ff;--on-brand:#071827;
 font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:var(--ink);background:var(--surface)}
@media(prefers-color-scheme:light){
 :root{color-scheme:light;--surface:#f6f8fb;--ink:#101a29;--muted:#485870;--line:#d7e0ea;--link:#005a9b;
 --panel:#fff;--sub:#f1f5fa;--warm:#a34a0a;--glow:#2c85fe0d;--brand:#0963ad;--on-brand:#fff}}
body{background:radial-gradient(ellipse 90% 540px at 50% 0,var(--glow),transparent)}
main{max-width:960px;padding:18px 28px 32px}a{color:var(--link);text-underline-offset:3px}
header{border-bottom:1px solid var(--line);padding-bottom:14px}
header a{font-size:.93rem}header .brand{color:var(--ink);font-size:1.14rem;letter-spacing:-.04em;gap:9px}
.brand img{border-radius:22%}header nav{align-items:center}header nav a:first-child{color:var(--muted)}
.help-intro{padding:clamp(28px,5vw,54px) 0 32px}h1{margin:0;letter-spacing:-.05em;font-weight:720}
p{margin:0;line-height:1.55;color:var(--muted);text-wrap:pretty}b{font-weight:620;color:var(--ink)}
.help-intro p{margin-top:12px;max-width:54ch}
.help-intro a{display:inline-flex;gap:10px;align-items:center;justify-content:center;margin-top:18px;padding:10px 18px;
 min-height:48px;border-radius:14px;color:var(--on-brand);background:var(--brand);text-decoration:none;
 font-weight:650;overflow-wrap:anywhere;max-width:100%}
svg{flex:none}.plans{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.plans section{border-radius:22px;background:var(--panel);border:1px solid var(--line);padding:22px;display:flex;flex-direction:column;min-width:0}
.plans h2{margin:0 0 18px;display:flex;align-items:center;letter-spacing:-.03em;gap:12px;font-size:1.28rem;line-height:1.22}
.plans h2 span{display:grid;place-items:center;border-radius:12px;width:40px;height:40px;flex:none;background:var(--sub);color:var(--link)}
#whop h2 span{color:var(--warm)}.plans p+p{margin-top:14px}
.help-actions{margin-top:auto;padding-top:20px}.help-actions a{display:flex;align-items:center;justify-content:space-between;gap:8px;
 min-height:46px;padding:10px 0;text-decoration:none;border-top:1px solid var(--line);font-weight:600;font-size:.96rem}
.help-actions a:last-child{margin-bottom:-6px}.help-actions a:hover{text-decoration:underline}
.help-tail{font-size:.92rem;padding-top:20px}footer{border-color:var(--line);margin-top:24px}footer p{margin-top:10px}
@media(max-width:740px){main{max-width:540px;padding:12px 18px 30px}
 header{gap:4px;flex-wrap:nowrap}header nav{gap:14px}.plans{grid-template-columns:1fr;gap:16px}
 .plans section{padding:19px}.plans h2{font-size:1.2rem;margin-bottom:15px}.help-intro{padding-bottom:26px}
 .help-intro a{width:100%}.help-actions{padding-top:17px}p{font-size:.97rem}footer p{font-size:.83rem}}
@media(max-width:370px){header nav a:first-child{display:none}main{padding-inline:14px}}
@media(max-width:290px){header{flex-wrap:wrap}.help-intro a{padding-inline:10px}.plans section{padding:14px}}
"""


_SUPPORT_HEADER = '<a class="brand" href="/"><img alt="" src="/apple-touch-icon.png" width="32" height="32">Prop Grader</a>'


def _app_contact():
    def icon(path, size=21):
        return (f'<svg aria-hidden="true" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
                f'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{path}</svg>')

    def link(url, label):
        arrow = icon('<path d="M6 18 18 6M7 6h11v11"/>', 17)
        return f'<a href="{url}" rel="noopener">{label}{arrow}</a>'

    mail = icon('<rect x="2" y="4" width="20" height="16" rx="4"/><path d="m3 6 9 7 9-7"/>')
    phone = icon('<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/>', 24)
    web = icon('<rect x="2" y="4" width="20" height="16" rx="3"/><path d="M2 9h20M6 6.5h.2m2.8 0h.2"/>', 23)
    email = html.escape(SUPPORT_EMAIL)
    contact = f'<a href="mailto:{email}">{mail}{email}</a>' if email else ""
    return (
        '<div class="help-intro"><h1>Contact support</h1>'
        '<p>Need help with the board, a player or your account? Email the Prop Grader team.</p>'
        f'{contact}</div><div class="plans">'
        f'<section id="apple"><h2><span>{phone}</span>Paid through Apple?</h2>'
        '<p>In Prop Grader, tap <b>Open my board</b> if you see it. Otherwise, tap <b>Plans</b>, then '
        '<b>Restore purchases</b>. Use the Apple Account you paid with. No Whop account needed.</p>'
        '<p>To change or cancel your plan, open <b>Settings</b>, tap your name and choose <b>Subscriptions</b>.</p>'
        '<div class="help-actions">'
        + link("https://apps.apple.com/account/subscriptions", "Manage Apple subscription")
        + link("https://reportaproblem.apple.com/", "Ask Apple for a refund")
        + '</div></section>'
        f'<section id="whop"><h2><span>{web}</span>Joined through Whop?</h2>'
        '<p>In Prop Grader, tap <b>Sign in</b> and continue with the Whop account you used at checkout. '
        'Your membership works on the web and in the iPhone app.</p>'
        '<p>To manage or cancel your membership, open <b>Orders</b> in Whop and select your plan.</p>'
        '<div class="help-actions">'
        + link("https://whop.com/@me/settings/orders/", "Open Whop orders")
        + link(WHOP_STORE, "1Time Esports on Whop")
        + '</div></section></div>'
        '<p class="help-tail">Already paying for Prop Grader? You only need one subscription. '
        'If you need help, leave passwords and payment details out of your email.</p>'
        '<p class="help-tail">Prop Grader is made by <a href="https://1timeesports.com/" rel="noopener">1Time Esports</a>.</p>'
    )


def _body(path, origin, pay_on=True, app_on=True, days=180, home_on=True, *, apple_on=False, delete_on=False, testers=False, genie_on=False, notify_on=False):
    title, desc, sections = PAGES[path]
    sections = sections and _named(sections, pay_on, app_on, days, home_on, apple_on=apple_on, delete_on=delete_on, testers=testers, genie_on=genie_on, notify_on=notify_on)
    esc = html.escape
    out = []
    support = path == "/contact" and apple_on
    if support:
        desc = "Get help with Prop Grader, restore App Store purchases or manage a Whop membership."
        out.append(_app_contact())
    elif sections is None:
        out.append(f"<h1>{esc(title)}</h1>{CONTACT_HTML}"
                   '<p>To cancel, change or check a membership, use your Whop account. '
                   'See also our <a href="/terms">Terms of Service</a> and <a href="/privacy">Privacy Policy</a>.</p>')
    else:
        day = PRIVACY_UPDATED if path == "/privacy" else (UPDATED if pay_on or app_on or genie_on else UPDATED_BEFORE)
        out.append(f'<h1>{esc(title)}</h1><p class="upd">Last updated {day}</p>')
        if path == "/terms":
            out.append('<p class="box">Prop Grader gives information and model estimates, not betting advice, and no outcome is '
                       'guaranteed. 18+ only (21+ where local law requires).</p>')
        for i, (h, paras) in enumerate(sections, 1):
            out.append(f'<h2 id="s{i}">{esc(h)}</h2>' + "".join(f"<p>{p}</p>" for p in paras))   # paragraphs: our own fixed copy
        out.append(f'<h2 id="contact">Contact</h2>{CONTACT_HTML}')
    url = origin + path
    brand = _SUPPORT_HEADER if support else '<a href="/">PROP <b>GRADER</b></a>'
    styles = CSS + _SUPPORT_CSS if support else CSS
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(title)} | Prop Grader</title><meta name="description" content="{esc(desc)}">'
            f'<link rel="canonical" href="{esc(url)}">'
            '<link rel="icon" href="/favicon.ico" sizes="any"><link rel="apple-touch-icon" href="/apple-touch-icon.png">'
            f'<style>{styles}</style></head><body><a class="skip" href="#main">Skip to content</a><main id="main">'
            f'<header>{brand}<nav aria-label="Site"><a href="/reviews">Reviews</a>'
            '<a href="/auth/login">Sign in</a></nav></header>'
            + "".join(out)
            + f'<footer><nav aria-label="Footer">{footer_links()}<a href="/reviews">Reviews</a></nav><p>Prop Grader by 1Time '
              f'Esports. Prop Grader gives chances, not certainties. Play only what you can afford to lose.</p><p>{AGE_LINE}</p>'
              '</footer></main></body></html>').encode("utf-8")


def page(path, *, iphone=False, member_host=False):
    """Keep the disclosure and all links identical across presentations."""
    import apple_purchase
    import genie_ai
    import landing_v3
    import notify
    import whop_auth
    apple, delete = apple_purchase.enabled(), whop_auth.delete_on()
    testers = apple and apple_purchase.testers_on()
    asks_google = path == "/privacy" and genie_ai.active()
    pixel = not (iphone or member_host) and landing_v3.whop_pixel_on()
    key = (path, _origin(), iphone, pixel, (apple, delete, testers, asks_google, notify.on()), *_switches(), *_signin_words())
    hit = _CACHE.get(key)
    if hit is None:
        with _LOCK:
            hit = _CACHE.get(key)
            if hit is None:
                if len(_CACHE) > 16:
                    _CACHE.clear()
                body = _body(path, key[1], *key[5:], apple_on=apple, delete_on=delete, testers=testers, genie_on=asks_google, notify_on=key[4][4])
                hit = _CACHE[key] = landing_v3.pixel_page(body) if pixel else body
    return hit


def handle_get(h, path):
    import iphone_welcome
    h._seo_index = True                                 # a public page: indexable on the canonical host, noindex elsewhere
    iphone = iphone_welcome.eligible("/", "", h.headers.get("User-Agent"))
    # Android Custom Tabs use an ordinary browser UA. The URL already separates the two hosts.
    member_host = (h.headers.get("Host") or "").strip().lower() in ("cs2-scout.onrender.com", "cs2-scout.onrender.com:443")
    body = page(path, iphone=iphone, member_host=member_host)
    key = ("legal-iphone" if iphone else "legal", path, _origin(), member_host, len(body))
    return h.send_shared(key, 200, body, "text/html; charset=utf-8",
                         {"Cache-Control": "private, no-store" if iphone or member_host else "public, max-age=3600",
                          "Vary": "Accept-Encoding, User-Agent"}, keep=600)
