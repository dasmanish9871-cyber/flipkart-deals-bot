import os
import re
import json
import time
import urllib.parse
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

# --- Configuration ---
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "@publiclinkmk").strip()
EARNKARO_COOKIE = os.environ.get("EARNKARO_COOKIE", "").strip()

# 7 Verified Active Public Telegram Deal Channels
SOURCE_CHANNELS = [
    "realearnkaro",
    "techtubeofficial",
    "Fq_Loot_Deals",
    "phone_loot_deals",
    "bulkdealsfk",
    "Shopping_deal_offerss",
    "techworldmarathi",
]

DB_FILE = "posted.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; OPPO A5 Pro 5G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
}


def get_ist_now():
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def load_posted():
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_posted(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def resolve_flipkart_url(short_url):
    """Short link (fktr.in / fkrt.co / bitli etc.) ko kholkar asli Flipkart URL nikalta hai"""
    try:
        resp = requests.get(short_url, headers=HEADERS, allow_redirects=True, timeout=10)
        final_url = resp.url
        if "flipkart.com" in final_url:
            parsed = urllib.parse.urlparse(final_url)
            clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            query = urllib.parse.parse_qs(parsed.query)
            if "pid" in query:
                clean_url += f"?pid={query['pid'][0]}"
            return clean_url
    except Exception:
        pass
    return None


def extract_product_id(fk_url):
    """Flipkart URL se unique Product ID nikalta hai taaki duplicate post na ho"""
    m = re.search(r"(itm[a-zA-Z0-9]+)", fk_url)
    if m:
        return m.group(1)
    m_pid = re.search(r"pid=([a-zA-Z0-9]+)", fk_url)
    if m_pid:
        return m_pid.group(1)
    return fk_url.split("?")[0]


def make_earnkaro_link(fk_url):
    """EarnKaro API se CSRF token lekar naya profit link (fktr.in) banata hai"""
    if not EARNKARO_COOKIE:
        return None
    session = requests.Session()
    ek_headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://earnkaro.com",
        "Referer": "https://earnkaro.com/create-earn-link",
        "Cookie": EARNKARO_COOKIE,
    }
    try:
        csrf_resp = session.get("https://earnkaro.com/pps/user/csrf", headers=ek_headers, timeout=12)
        csrf_data = csrf_resp.json()
        token = csrf_data.get("code", "")
        if not token:
            print("CSRF token nahi mila - Cookie expire ho sakti hai.")
            return None

        post_headers = ek_headers.copy()
        post_headers["Content-Type"] = "application/json"
        post_headers["Csrf-Token"] = token

        link_resp = session.post(
            "https://earnkaro.com/pps/user/makeearnlink",
            headers=post_headers,
            json={"link": fk_url},
            timeout=12,
        )
        res_json = link_resp.json()
        if res_json.get("code") == "success" and res_json.get("shared_link"):
            return res_json["shared_link"]
    except Exception as e:
        print(f"EarnKaro error: {e}")
    return None


def parse_discount_and_price(text):
    """Message text se discount % aur price nikalta hai"""
    discount = 0
    disc_matches = re.findall(r"(\d{2})\s*%\s*off", text, re.IGNORECASE)
    if disc_matches:
        discount = max(int(x) for x in disc_matches)

    price = 0
    price_matches = re.findall(r"(?:₹|Rs\.?|@)\s*(\d[\d,]*)", text, re.IGNORECASE)
    nums = [int(p.replace(",", "")) for p in price_matches if p.replace(",", "").isdigit()]
    valid_nums = [n for n in nums if 10 <= n <= 150000]
    if valid_nums:
        price = min(valid_nums)

    return discount, price


def scrape_telegram_channels():
    """Sabhi public Telegram channels se taza Flipkart deals aur photo nikalta hai"""
    deals = []
    for channel in SOURCE_CHANNELS:
        url = f"https://t.me/s/{channel}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=10)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            messages = soup.select(".tgme_widget_message_wrap")[-12:]

            for msg in messages:
                text_el = msg.select_one(".tgme_widget_message_text")
                if not text_el:
                    continue
                raw_text = text_el.get_text("\n", strip=True)

                if any(w in raw_text.lower() for w in ["add folder", "referral contest", "win amazon gift", "spin link"]):
                    continue

                links = [a["href"] for a in text_el.select("a[href]")]
                target_link = None
                for l in links:
                    if any(dom in l for dom in ["fktr.in", "fkrt.co", "fkrt.cc", "flipkart.com", "bitli.in"]):
                        target_link = l
                        break
                if not target_link:
                    continue

                photo_url = None
                photo_el = msg.select_one(".tgme_widget_message_photo_wrap")
                if photo_el and photo_el.get("style"):
                    m_img = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", photo_el["style"])
                    if m_img:
                        photo_url = m_img.group(1)

                discount, price = parse_discount_and_price(raw_text)

                lines = [ln.strip() for ln in raw_text.split("\n") if ln.strip() and "http" not in ln and "@" not in ln]
                title = lines[0][:110] if lines else "Flipkart Top Deal"
                desc = " | ".join(lines[1:3])[:160] if len(lines) > 1 else "Limited time Flipkart discount offer."

                deals.append({
                    "source": channel,
                    "raw_link": target_link,
                    "title": title,
                    "desc": desc,
                    "discount": discount,
                    "price": price,
                    "photo": photo_url,
                })
        except Exception as e:
            print(f"Channel {channel} skip: {e}")
    return deals


def send_telegram_deal(deal, ek_link):
    """Photo aur profit link ke saath aapke channel par post bhejta hai"""
    disc_line = f"💥 <b>Discount:</b> {deal['discount']}% OFF\n" if deal["discount"] > 0 else ""
    price_line = f"💰 <b>Deal Price:</b> ₹{deal['price']}\n" if deal["price"] > 0 else ""

    caption = (
        f"🔥 <b>{deal['title']}</b>\n\n"
        f"{disc_line}"
        f"{price_line}"
        f"📝 {deal['desc']}\n\n"
        f"🛒 <b>Abhi Kharidein (Flipkart):</b>\n👉 {ek_link}"
    )

    if deal.get("photo"):
        api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        payload = {
            "chat_id": CHAT_ID,
            "photo": deal["photo"],
            "caption": caption,
            "parse_mode": "HTML",
        }
        r = requests.post(api_url, data=payload, timeout=15)
        if r.status_code == 200:
            return True

    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": caption,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    r = requests.post(api_url, data=payload, timeout=15)
    return r.status_code == 200


def main():
    ist_now = get_ist_now()
    hour = ist_now.hour
    minute = ist_now.minute
    print(f"Bot chalu hua (IST): {ist_now.strftime('%Y-%m-%d %H:%M:%S')}")

    # Raat 11:00 PM (23) se subah 5:00 AM (5) tak band rakhein
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    if event_name == "schedule" and (hour >= 23 or hour < 5):
        print("Raat ka samay hai (11 PM - 5 AM), bot band hai.")
        return

    # Subah 6 baje ya shaam 6 baje (ya manual test) = Daily Top 5-6 Deals mode
    is_daily_top_mode = (hour in [6, 18] and minute < 25) or (event_name == "workflow_dispatch")
    max_posts = 6 if is_daily_top_mode else 2
    min_discount_required = 20 if is_daily_top_mode else 50

    posted_db = load_posted()
    raw_deals = scrape_telegram_channels()
    raw_deals.sort(key=lambda x: x["discount"], reverse=True)

    posted_count = 0
    for deal in raw_deals:
        if posted_count >= max_posts:
            break

        if deal["discount"] < min_discount_required and not is_daily_top_mode:
            continue

        fk_url = resolve_flipkart_url(deal["raw_link"])
        if not fk_url:
            continue

        prod_id = extract_product_id(fk_url)
        new_price = deal["price"]

        # Duplicate check: pehle post ho chuka hai to tabhi dalein jab daam 40% se zyada gira ho
        if prod_id in posted_db:
            old_price = posted_db[prod_id].get("price", 0)
            if old_price > 0 and new_price > 0 and new_price <= (old_price * 0.60):
                print(f"Bada price drop mila! {old_price} -> {new_price}")
            else:
                continue

        ek_link = make_earnkaro_link(fk_url)
        if not ek_link:
            continue

        if send_telegram_deal(deal, ek_link):
            posted_db[prod_id] = {
                "price": new_price,
                "title": deal["title"],
                "time": ist_now.isoformat(),
            }
            posted_count += 1
            print(f"Post ho gaya ({posted_count}/{max_posts}): {deal['title']}")
            time.sleep(2)

    save_posted(posted_db)
    print(f"Kaam poora! Kul {posted_count} deals post hui.")


if __name__ == "__main__":
    main()
              
