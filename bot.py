import os
import re
import json
import asyncio
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse, parse_qs
import requests
from bs4 import BeautifulSoup
from telethon import TelegramClient
from telethon.sessions import StringSession

# --- Configuration ---
API_ID = int(os.environ.get("TG_API_ID", "0").strip())
API_HASH = os.environ.get("TG_API_HASH", "").strip()
SESSION_STR = os.environ.get("TG_SESSION", "").strip()
CONVERTER_BOT = "ekconverter9bot"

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
    "TrickXpert",
    "DesiDime",
    "indiadesire",
]

DB_FILE = "posted.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9",
}


def get_ist_now():
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def load_posted():
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def save_posted(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def extract_product_id(final_url):
    """Asli product URL se unique Product ID nikalna."""
    u = final_url.lower()
    m_amz = re.search(r"/(?:dp|gp/product)/([a-z0-9]{10})", u)
    if m_amz:
        return f"amz_{m_amz.group(1)}", True

    parsed = urlparse(final_url)
    qs = parse_qs(parsed.query)
    if "pid" in qs and qs["pid"]:
        return f"fk_{qs['pid'][0].lower()}", True
    m_fk = re.search(r"/p/(itm[a-z0-9]+)", u)
    if m_fk:
        return f"fk_{m_fk.group(1)}", True

    m_myn = re.search(r"/(\d{6,12})/buy", u)
    if m_myn:
        return f"myn_{m_myn.group(1)}", True

    clean_path = f"{parsed.netloc}{parsed.path}".rstrip("/")
    return f"url_{clean_path[:80]}", False


def is_valid_product_image(img_url):
    """Generic brand logo (Myntra/Amazon/Flipkart logo) ko filter karna."""
    if not img_url or not img_url.startswith("http"):
        return False
    low = img_url.lower()
    bad_keywords = [
        "logo", "icon", "placeholder", "linkredirect", "og-image", "og_image",
        "share", "default", "myntra.com/assets", "amazon-og", "flipkart-og",
        "promos", "banner", "social"
    ]
    if any(b in low for b in bad_keywords):
        return False
    # Asli product images aam taur par CDN paths (m.media-amazon, rukminim, assets.myntassets) par hoti hain
    good_cdns = ["media-amazon.com/images/i/", "rukminim", "myntassets.com/", "telesco.pe/file/"]
    return any(c in low for c in good_cdns)


def inspect_product_link(short_url):
    """Link ke andar jakar asli URL, Product ID, price aur sirf asli product photo nikalna."""
    info = {
        "final_url": short_url,
        "product_id": None,
        "is_single_product": False,
        "page_price": None,
        "page_image": None,
        "store": "Online",
    }
    try:
        resp = requests.get(short_url, headers=HEADERS, timeout=8, allow_redirects=True)
        final_url = resp.url
        info["final_url"] = final_url
        pid, is_single = extract_product_id(final_url)
        info["product_id"] = pid
        info["is_single_product"] = is_single

        low_u = final_url.lower()
        if "amazon." in low_u:
            info["store"] = "Amazon"
        elif "flipkart." in low_u:
            info["store"] = "Flipkart"
        elif "myntra." in low_u:
            info["store"] = "Myntra"

        # Sirf single product page se hi og:image uthayein (collection pages se brand logo aata hai)
        if is_single and resp.status_code == 200 and len(resp.text) > 1000:
            soup = BeautifulSoup(resp.text, "html.parser")
            og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
            if og_img and og_img.get("content"):
                cand = og_img["content"].strip()
                if is_valid_product_image(cand):
                    info["page_image"] = cand

            price_meta = soup.find("meta", property="product:price:amount") or soup.find("meta", property="og:price:amount")
            if price_meta and price_meta.get("content"):
                try:
                    info["page_price"] = int(float(price_meta["content"].replace(",", "")))
                except Exception:
                    pass
    except Exception:
        pid, is_single = extract_product_id(short_url)
        info["product_id"] = pid
        info["is_single_product"] = is_single

    return info


def extract_price_and_discount(text):
    disc = 0
    m = re.search(r"(\d{1,2})\s*%\s*(?:off|discount|flat)", text, re.IGNORECASE)
    if m:
        disc = int(m.group(1))

    prices = [int(p.replace(",", "")) for p in re.findall(r"(?:₹|Rs\.?|@)\s*([\d,]+)", text, re.IGNORECASE)]
    prices = sorted(list(set([p for p in prices if 10 <= p <= 200000])))

    current_price = prices[0] if prices else None
    if not disc and len(prices) >= 2 and prices[-1] > prices[0]:
        disc = round(((prices[-1] - prices[0]) / prices[-1]) * 100)

    return current_price, disc


def build_human_caption(raw_text, store, discount):
    """Links ko alag clean line par rakhna taaki mobile par link beech se na toote."""
    url_pattern = re.compile(r"(https?://\S+)")
    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]

    cleaned = []
    skip_next = False
    for line in lines:
        low = line.lower()
        if low == "via":
            skip_next = True
            continue
        if skip_next:
            skip_next = False
            if line.startswith("@"):
                continue
        if any(w in low for w in ["join @", "subscribe", "telegram.me", "t.me/", "forwarded from", "via @"]):
            continue
        if line.startswith("@"):
            continue
        line = re.sub(r"^(?:link|buy\s*link|order\s*now|shop\s*now)\s*[:\-]\s*", "", line, flags=re.IGNORECASE).strip()
        if line:
            cleaned.append(line)

    body = []
    i = 0
    while i < len(cleaned):
        curr = cleaned[i]
        nxt = cleaned[i + 1] if i + 1 < len(cleaned) else ""

        # Case 1: Label ek line mein aur Link agali line mein
        if not url_pattern.search(curr) and url_pattern.match(nxt) and len(curr) <= 35:
            lbl = curr.rstrip(":- ").strip()
            body.append(f"• {lbl}\n👉 {nxt}")
            i += 2
            continue

        # Case 2: Ek hi line mein Label + Link dono (unhe 2 clean lines mein todein taaki URL wrap na ho)
        if url_pattern.search(curr):
            parts = url_pattern.split(curr)
            for p in parts:
                p = p.strip()
                if not p:
                    continue
                if url_pattern.match(p):
                    body.append(f"👉 {p}")
                else:
                    lbl = p.rstrip(":- ").strip()
                    if lbl:
                        body.append(f"• {lbl}")
            i += 1
            continue

        body.append(curr)
        i += 1

    t = raw_text.lower()
    if any(k in t for k in ["shirt", "tshirt", "jeans", "kurta", "kurti", "saree", "dress", "jacket", "clothing", "wear", "size"]):
        head = f"👕 {store} Fashion Loot" + (f" ({discount}% Off)" if discount >= 50 else "")
        tail = "Apna size jaldi check kar lein, stock fast khatam hota hai."
    elif any(k in t for k in ["shoe", "sneaker", "sandal", "slipper", "footwear", "campus", "puma", "nike", "adidas"]):
        head = f"👟 {store} Footwear Deal" + (f" ({discount}% Off)" if discount >= 50 else "")
        tail = "Common sizes jaldi out of stock ho jate hain."
    elif any(k in t for k in ["phone", "watch", "smartwatch", "earbuds", "tws", "charger", "powerbank", "trimmer", "speaker", "headphone"]):
        head = f"⚡ {store} Price Drop Alert"
        tail = "Rate kabhi bhi wapas badh sakta hai."
    else:
        head = f"🔥 {store} Loot Deal" + (f" ({discount}% Off)" if discount >= 50 else "")
        tail = "Limited stock offer — zaroorat ho to check karein."

    return f"{head}\n\n" + "\n".join(body) + f"\n\n💡 {tail}"


def download_image(img_url):
    if not img_url:
        return None
    try:
        r = requests.get(img_url, headers=HEADERS, timeout=8)
        # 5 KB se chhoti file aksar icon/placeholder hoti hai, use ignore karein
        if r.status_code == 200 and len(r.content) > 5000:
            path = "temp_deal.jpg"
            with open(path, "wb") as f:
                f.write(r.content)
            return path
    except Exception:
        pass
    return None


def scrape_channel(channel_username):
    url = f"https://t.me/s/{channel_username}"
    deals = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return deals
        soup = BeautifulSoup(resp.text, "html.parser")
        messages = soup.find_all("div", class_="tgme_widget_message_wrap")[-10:]

        for msg in messages:
            text_div = msg.find("div", class_="tgme_widget_message_text")
            if not text_div:
                continue
            raw_text = text_div.get_text("\n", strip=True)

            links = []
            for a in text_div.find_all("a", href=True):
                href = a["href"]
                if any(k in href.lower() for k in [
                    "flipkart.com", "fkrt", "fktr",
                    "amazon.in", "amzn",
                    "myntra.com", "myntr",
                    "bitli", "extp", "wishlink", "ekaro"
                ]):
                    links.append(href)

            # 4 se zyada links wali badi category lists ko skip karein taaki single product deals aayein
            if not links or len(links) > 4:
                continue

            tg_img = None
            photo_wrap = msg.find("a", class_="tgme_widget_message_photo_wrap")
            if photo_wrap and photo_wrap.get("style"):
                m = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", photo_wrap["style"])
                if m and is_valid_product_image(m.group(1)):
                    tg_img = m.group(1)

            text_price, disc = extract_price_and_discount(raw_text)

            deals.append({
                "channel": channel_username,
                "raw_text": raw_text,
                "first_link": links[0],
                "text_price": text_price,
                "discount": disc,
                "tg_image": tg_img,
            })
    except Exception as e:
        print(f"Channel error ({channel_username}): {e}", flush=True)
    return deals


async def forward_to_converter(selected_deals, posted, now):
    sent_count = 0
    async with TelegramClient(StringSession(SESSION_STR), API_ID, API_HASH) as client:
        bot_entity = await client.get_entity(CONVERTER_BOT)

        for d in selected_deals:
            local_img = download_image(d["final_image"])
            try:
                if local_img and os.path.exists(local_img):
                    await client.send_file(bot_entity, file=local_img, caption=d["caption"][:950])
                else:
                    await client.send_message(bot_entity, d["caption"][:950], link_preview=False)

                posted[d["product_id"]] = {
                    "price": d["final_price"],
                    "store": d["store"],
                    "time": now.isoformat(),
                }
                sent_count += 1
                print(f"Sent ({d['store']} | Photo: {bool(local_img)} | ₹{d['final_price']}): {d['caption'][:35].replace(chr(10), ' ')}...", flush=True)
                await asyncio.sleep(5)
            except Exception as e:
                print(f"Send error: {e}", flush=True)
            finally:
                if local_img and os.path.exists(local_img):
                    os.remove(local_img)

    return sent_count


def main():
    if not API_ID or not API_HASH or not SESSION_STR:
        print("Error: TG_API_ID, TG_API_HASH ya TG_SESSION missing hai!", flush=True)
        return

    now = get_ist_now()
    hour = now.hour
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    print(f"Bot chalu hua (IST): {now.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    if event_name != "workflow_dispatch" and (hour >= 23 or hour < 5):
        print("Night mode (11 PM - 5 AM): Band hai.", flush=True)
        return

    posted = load_posted()
    is_peak_slot = (event_name == "workflow_dispatch") or (hour in [6, 13, 18] and now.minute < 35)
    min_discount = 50 if is_peak_slot else 60
    max_posts = 6 if is_peak_slot else 2

    all_candidates = []
    for ch in SOURCE_CHANNELS:
        all_candidates.extend(scrape_channel(ch))

    # Jin deals mein photo hai aur discount zyada hai unhe priority dein
    all_candidates.sort(key=lambda x: (bool(x["tg_image"]), x["discount"]), reverse=True)

    verified_deals = []
    seen_ids_this_run = set()

    for item in all_candidates:
        if len(verified_deals) >= max_posts:
            break
        if item["discount"] < min_discount:
            continue

        link_data = inspect_product_link(item["first_link"])
        pid = link_data["product_id"]
        if not pid or pid in seen_ids_this_run:
            continue

        current_price = link_data["page_price"] or item["text_price"] or 0

        if pid in posted and isinstance(posted[pid], dict):
            old_price = posted[pid].get("price", 0)
            if old_price and current_price and current_price <= (old_price * 0.5):
                print(f"Big Price Drop! {pid}: ₹{old_price} -> ₹{current_price}", flush=True)
            else:
                continue

        final_img = item["tg_image"] or link_data["page_image"]
        store = link_data["store"]
        caption = build_human_caption(item["raw_text"], store, item["discount"])

        seen_ids_this_run.add(pid)
        verified_deals.append({
            "product_id": pid,
            "final_price": current_price,
            "store": store,
            "final_image": final_img,
            "caption": caption,
        })

    sent_count = asyncio.run(forward_to_converter(verified_deals, posted, now))
    save_posted(posted)
    print(f"Kaam poora! Kul {sent_count} unique deals bheji gayin.", flush=True)


if __name__ == "__main__":
    main()
