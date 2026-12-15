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
EARNKARO_RID = "4529567"

# 9 Verified Active Public Telegram Deal Channels
SOURCE_CHANNELS = [
    "realearnkaro",
    "techtubeofficial",
    "Fq_Loot_Deals",
    "phone_loot_deals",
    "bulkdealsfk",
    "Shopping_deal_offerss",
    "techworldmarathi",
    "DealsMagnet",
    "LootDealsOfficial",
]

DB_FILE = "posted.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; OPPO A5 Pro 5G) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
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


def clean_flipkart_url(url):
    parsed = urllib.parse.urlparse(url)
    path = parsed.path
    if "visitretailer" in path.lower() or path in ["", "/"]:
        return None
    query_params = urllib.parse.parse_qs(parsed.query)
    pid = query_params.get("pid", [""])[0]
    base = f"https://www.flipkart.com{path}"
    if pid:
        return f"{base}?pid={pid}"
    return base


def resolve_flipkart_url(short_url):
    """US server block se bachkar short link ka asli Flipkart URL nikalta hai"""
    if "flipkart.com" in short_url:
        return clean_flipkart_url(short_url)

    # 1. Direct redirect check (HEAD/GET without body)
    try:
        resp = requests.get(short_url, headers=HEADERS, allow_redirects=True, timeout=8, stream=True)
        final_url = resp.url
        resp.close()
        if "flipkart.com" in final_url:
            cleaned = clean_flipkart_url(final_url)
            if cleaned:
                return cleaned
    except Exception:
        pass

    # 2. Bypass via Jina Reader proxy if direct blocked
    try:
        proxy_url = f"https://r.jina.ai/{short_url}"
        r = requests.get(proxy_url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=12)
        if r.status_code == 200:
            matches = re.findall(r"https?://(?:www\.)?flipkart\.com/[^\s\)\"'>]+", r.text)
            for m in matches:
                cleaned = clean_flipkart_url(m)
                if cleaned and ("/p/" in cleaned or "pid=" in cleaned):
                    return cleaned
    except Exception:
        pass

    return None


def fetch_flipkart_image(fk_url):
    """Flipkart block hone par Jina Reader proxy ke zariye product photo nikalta hai"""
    try:
        proxy_url = f"https://r.jina.ai/{fk_url}"
        r = requests.get(proxy_url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=12)
        if r.status_code == 200:
            imgs = re.findall(r"https?://rukminim\d*\.flixcart\.com/image/[^\s\)\"'>]+", r.text)
            for img in imgs:
                if any(ext in img.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                    return img.replace("http://", "https://")
    except Exception:
        pass
    return None


def make_earnkaro_link(flipkart_url):
    """Clean ekaro deep-link format (bina platform=web ke, jisse 400 error nahi aata)"""
    encoded_url = urllib.parse.quote(flipkart_url, safe="")
    return f"https://ekaro.in/enkr2020/?url={encoded_url}&ref={EARNKARO_RID}"


def extract_discount_and_prices(text):
    disc = 0
    disc_match = re.search(r"(\d{1,2})\s*%\s*(?:off|discount|flat)", text, re.IGNORECASE)
    if disc_match:
        disc = int(disc_match.group(1))

    prices = re.findall(r"(?:₹|Rs\.?|@)\s*([\d,]+)", text, re.IGNORECASE)
    nums = []
    for p in prices:
        try:
            val = int(p.replace(",", ""))
            if 10 <= val <= 200000:
                nums.append(val)
        except ValueError:
            pass

    deal_price = None
    mrp = None
    if len(nums) >= 2:
        nums_sorted = sorted(list(set(nums)))
        if len(nums_sorted) >= 2:
            deal_price = nums_sorted[0]
            mrp = nums_sorted[-1]
            if disc == 0 and mrp > deal_price:
                disc = round(((mrp - deal_price) / mrp) * 100)
    elif len(nums) == 1:
        deal_price = nums[0]

    return disc, deal_price, mrp


def clean_title(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    clean_lines = []
    for line in lines:
        if "http://" in line or "https://" in line or "t.me/" in line:
            continue
        if "master link" in line.lower() or len(line) < 4:
            continue
        clean_lines.append(line)
    title = " | ".join(clean_lines[:2]) if clean_lines else "Flipkart Loot Deal"
    return title[:180]


def scrape_channel(channel_username):
    url = f"https://t.me/s/{channel_username}"
    deals = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return deals
        soup = BeautifulSoup(resp.text, "html.parser")
        messages = soup.find_all("div", class_="tgme_widget_message_wrap")[-15:]

        for msg in messages:
            text_div = msg.find("div", class_="tgme_widget_message_text")
            if not text_div:
                continue
            raw_text = text_div.get_text("\n", strip=True)

            links = []
            for a in text_div.find_all("a", href=True):
                href = a["href"]
                if any(k in href.lower() for k in ["flipkart.com", "fkrt", "fktr", "bitli", "extp", "wishlink"]):
                    if "amzn" not in href.lower():
                        links.append(href)

            if not links:
                continue

            img_url = None
            photo_wrap = msg.find("a", class_="tgme_widget_message_photo_wrap")
            if photo_wrap and photo_wrap.get("style"):
                m = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", photo_wrap["style"])
                if m:
                    img_url = m.group(1)

            disc, deal_price, mrp = extract_discount_and_prices(raw_text)
            title = clean_title(raw_text)

            deals.append({
                "channel": channel_username,
                "title": title,
                "raw_link": links[0],
                "discount": disc,
                "deal_price": deal_price,
                "mrp": mrp,
                "image": img_url,
            })
    except Exception as e:
        print(f"Channel error ({channel_username}): {e}", flush=True)
    return deals


def send_telegram_deal(deal, ek_link):
    price_line = ""
    if deal["deal_price"] and deal["mrp"] and deal["mrp"] > deal["deal_price"]:
        price_line = f"💰 <b>Deal Price: ₹{deal['deal_price']:,}</b> (MRP: <s>₹{deal['mrp']:,}</s>)\n"
    elif deal["deal_price"]:
        price_line = f"💰 <b>Deal Price: ₹{deal['deal_price']:,}</b>\n"

    disc_line = f"🔥 <b>Discount: {deal['discount']}% OFF</b>\n" if deal["discount"] > 0 else ""

    caption = (
        f"🛍️ <b>{deal['title']}</b>\n\n"
        f"{price_line}"
        f"{disc_line}"
        f"🛒 <a href=\"{ek_link}\"><b>Buy Now on Flipkart</b></a>\n\n"
        f"👉 Join @publiclinkmk for fastest loot deals!"
    )

    if deal["image"]:
        api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        payload = {
            "chat_id": CHAT_ID,
            "photo": deal["image"],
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
    if not BOT_TOKEN:
        print("Error: TELEGRAM_BOT_TOKEN missing!", flush=True)
        return

    now = get_ist_now()
    hour = now.hour
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    print(f"Bot chalu hua (IST): {now.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    if event_name != "workflow_dispatch" and (hour >= 23 or hour < 5):
        print("Night mode (11 PM - 5 AM): Abhi post nahi hoga.", flush=True)
        return

    posted = load_posted()
    is_top_deals_slot = (event_name == "workflow_dispatch") or (hour in [6, 18] and now.minute < 35)

    all_candidates = []
    for ch in SOURCE_CHANNELS:
        ch_deals = scrape_channel(ch)
        all_candidates.extend(ch_deals)

    print(f"Kul {len(all_candidates)} candidate messages mile.", flush=True)

    valid_deals = []
    seen_urls = set()

    for d in all_candidates:
        if not is_top_deals_slot and d["discount"] < 50:
            continue

        fk_url = resolve_flipkart_url(d["raw_link"])
        if not fk_url or fk_url in posted or fk_url in seen_urls:
            continue

        if not d["image"]:
            d["image"] = fetch_flipkart_image(fk_url)

        seen_urls.add(fk_url)
        d["fk_url"] = fk_url
        valid_deals.append(d)

        if len(valid_deals) >= (6 if is_top_deals_slot else 4):
            break

    valid_deals.sort(key=lambda x: x["discount"], reverse=True)
    limit = 6 if is_top_deals_slot else 4
    selected = valid_deals[:limit]

    sent_count = 0
    for d in selected:
        ek_link = make_earnkaro_link(d["fk_url"])
        if send_telegram_deal(d, ek_link):
            posted[d["fk_url"]] = {
                "title": d["title"],
                "time": now.isoformat(),
                "discount": d["discount"],
            }
            sent_count += 1
            print(f"Posted: {d['title'][:50]}...", flush=True)
            time.sleep(2)

    save_posted(posted)
    print(f"Kaam poora! Kul {sent_count} deals post hui.", flush=True)


if __name__ == "__main__":
    main()
