import os
import re
import json
import random
import asyncio
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup
from telethon import TelegramClient
from telethon.sessions import StringSession

# --- Configuration ---
API_ID = int(os.environ.get("TG_API_ID", "0").strip())
API_HASH = os.environ.get("TG_API_HASH", "").strip()
SESSION_STR = os.environ.get("TG_SESSION", "").strip()
CONVERTER_BOT = "ekconverter9bot"  # Aapka EarnKaro Converter Bot

# 12 Active Telegram Deal Channels (Flipkart + Amazon + Myntra)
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


def extract_discount(text):
    disc = 0
    m = re.search(r"(\d{1,2})\s*%\s*(?:off|discount|flat)", text, re.IGNORECASE)
    if m:
        disc = int(m.group(1))
    else:
        prices = [int(p.replace(",", "")) for p in re.findall(r"(?:₹|Rs\.?|@)\s*([\d,]+)", text, re.IGNORECASE)]
        prices = sorted(list(set([p for p in prices if 10 <= p <= 200000])))
        if len(prices) >= 2 and prices[-1] > prices[0]:
            disc = round(((prices[-1] - prices[0]) / prices[-1]) * 100)
    return disc


def get_natural_context(raw_text, discount):
    """Offer ke type aur product ke hisab se natural human-style opening aur closing."""
    t = raw_text.lower()

    # Store detect karein
    if any(k in t for k in ["myntra", "myntr"]):
        store = "Myntra"
    elif any(k in t for k in ["amazon", "amzn"]):
        store = "Amazon"
    elif any(k in t for k in ["flipkart", "fkrt", "fktr"]):
        store = "Flipkart"
    else:
        store = "Online"

    # Category ke hisab se natural note
    if any(k in t for k in ["shirt", "tshirt", "t-shirt", "jeans", "kurta", "kurti", "saree", "dress", "jacket", "hoodie", "clothing", "wear", "libas", "highlander", "roadster", "size"]):
        if discount >= 75:
            opener = f"👕 {store} Fashion Loot ({discount}% Off)"
        else:
            opener = f"👕 {store} Fashion Deal"
        note = "Apna size jaldi check kar lein, stock fast khatam hota hai."

    elif any(k in t for k in ["shoe", "sneaker", "sandal", "slipper", "boot", "footwear", "campus", "puma", "nike", "adidas"]):
        opener = f"👟 {store} Footwear Offer" + (f" ({discount}% Off)" if discount >= 60 else "")
        note = "Common sizes jaldi out of stock ho jate hain."

    elif any(k in t for k in ["phone", "iphone", "watch", "smartwatch", "earbuds", "tws", "charger", "powerbank", "laptop", "trimmer", "speaker", "headphone", "boat", "noise"]):
        opener = f"⚡ {store} Price Drop Alert"
        note = "Rate kabhi bhi wapas badh sakta hai, zaroorat ho to turant grab karein."

    elif any(k in t for k in ["grocery", "soap", "shampoo", "oil", "detergent", "pack of", "combo", "kitchen", "bottle", "bedsheet"]):
        opener = f"🏠 {store} Daily Essentials Deal"
        note = "Ghar ke kaam ki badiya bachat deal hai."

    else:
        if discount >= 75:
            opener = f"🔥 {store} Loot Offer ({discount}% Off)"
        elif discount >= 50:
            opener = f"💥 {store} Best Deal ({discount}% Off)"
        else:
            opener = f"🛍️ {store} Offer Update"
        note = "Offer price kabhi bhi change ho sakta hai."

    return opener, note


def format_human_post(raw_text, discount):
    """Purane channel ka spam hata kar natural human-style post banana."""
    url_pattern = re.compile(r"(https?://\S+)")
    raw_lines = [l.strip() for l in raw_text.splitlines() if l.strip()]

    cleaned_lines = []
    skip_next_if_username = False

    for line in raw_lines:
        l_low = line.lower()

        # 'via' ke baad agali line mein '@ConfluxBot' aata hai — dono hatayein
        if l_low == "via":
            skip_next_if_username = True
            continue
        if skip_next_if_username:
            skip_next_if_username = False
            if line.startswith("@"):
                continue

        # Purane channels ke naam, credit ya spam lines hatayein
        if any(w in l_low for w in ["join @", "subscribe", "telegram.me", "t.me/", "forwarded from", "share with", "via @"]):
            continue
        if line.startswith("@"):
            continue

        # Purane 'Link:' / 'Buy:' prefix saaf karein
        line = re.sub(r"^(?:link|buy\s*link|order\s*now|shop\s*now)\s*[:\-]\s*", "", line, flags=re.IGNORECASE).strip()
        if line:
            cleaned_lines.append(line)

    # Size-wise links vs Single link ko alag-alag clean tarike se format karein
    url_count = sum(1 for l in cleaned_lines if url_pattern.search(l))
    formatted_body = []
    i = 0

    while i < len(cleaned_lines):
        curr = cleaned_lines[i]
        nxt = cleaned_lines[i + 1] if i + 1 < len(cleaned_lines) else ""

        # Case 1: 'Size L :' ek line mein aur link agali line mein hai
        if not url_pattern.search(curr) and url_pattern.match(nxt) and len(curr) <= 32:
            label = curr.rstrip(":- ").strip()
            formatted_body.append(f"• {label} 👉 {nxt}")
            i += 2
            continue

        # Case 2: Ek hi line mein label + link dono hain (e.g. 'Shirts : https://...')
        if url_pattern.search(curr):
            parts = url_pattern.split(curr)
            line_buf = []
            for p in parts:
                p = p.strip()
                if not p:
                    continue
                if url_pattern.match(p):
                    if url_count == 1 and not line_buf:
                        line_buf.append(f"Buy Now 👇\n{p}")
                    else:
                        line_buf.append(f"👉 {p}")
                else:
                    clean_lbl = p.rstrip(":- ").strip()
                    if clean_lbl:
                        line_buf.append(f"• {clean_lbl}")
            formatted_body.append(" ".join(line_buf))
            i += 1
            continue

        formatted_body.append(curr)
        i += 1

    opener, note = get_natural_context(raw_text, discount)
    body_text = "\n".join(formatted_body)

    final_post = f"{opener}\n\n{body_text}\n\n💡 {note}"
    return final_post[:950]


def download_image(img_url):
    if not img_url:
        return None
    try:
        r = requests.get(img_url, headers=HEADERS, timeout=10)
        if r.status_code == 200 and len(r.content) > 1000:
            file_path = "temp_deal.jpg"
            with open(file_path, "wb") as f:
                f.write(r.content)
            return file_path
    except Exception as e:
        print(f"Image download skip: {e}", flush=True)
    return None


def scrape_channel(channel_username):
    url = f"https://t.me/s/{channel_username}"
    deals = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10)
        if resp.status_code != 200:
            return deals
        soup = BeautifulSoup(resp.text, "html.parser")
        messages = soup.find_all("div", class_="tgme_widget_message_wrap")[-12:]

        for msg in messages:
            text_div = msg.find("div", class_="tgme_widget_message_text")
            if not text_div:
                continue
            raw_text = text_div.get_text("\n", strip=True)

            # Flipkart, Amazon aur Myntra teeno ke links check karein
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

            if not links:
                continue

            # Original post ki photo URL nikalna (single ya album photo dono check karein)
            img_url = None
            photo_wrap = msg.find("a", class_="tgme_widget_message_photo_wrap")
            if photo_wrap and photo_wrap.get("style"):
                m = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", photo_wrap["style"])
                if m:
                    img_url = m.group(1)

            post_link = msg.find("a", class_="tgme_widget_message_date")
            msg_id = post_link["href"].split("/")[-1] if post_link and post_link.get("href") else raw_text[:30]
            unique_key = f"{channel_username}_{msg_id}"

            disc = extract_discount(raw_text)
            clean_post = format_human_post(raw_text, disc)

            if len(clean_post) < 35:
                continue

            deals.append({
                "key": unique_key,
                "channel": channel_username,
                "text": clean_post,
                "discount": disc,
                "image": img_url,
            })
    except Exception as e:
        print(f"Channel error ({channel_username}): {e}", flush=True)
    return deals


async def forward_to_converter(selected_deals, posted, now):
    sent_count = 0
    async with TelegramClient(StringSession(SESSION_STR), API_ID, API_HASH) as client:
        bot_entity = await client.get_entity(CONVERTER_BOT)

        for d in selected_deals:
            local_img = download_image(d["image"])
            try:
                if local_img and os.path.exists(local_img):
                    await client.send_file(bot_entity, file=local_img, caption=d["text"])
                else:
                    # link_preview=False rakhne se trackingv3 ka bada logo box nahi aayega
                    await client.send_message(bot_entity, d["text"], link_preview=False)

                posted[d["key"]] = {
                    "channel": d["channel"],
                    "time": now.isoformat(),
                    "discount": d["discount"],
                }
                sent_count += 1
                status_tag = "With Photo" if local_img else "Clean Text"
                print(f"Sent ({status_tag}) to @{CONVERTER_BOT}: {d['text'][:40].replace(chr(10), ' ')}...", flush=True)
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
        print("Night mode (11 PM - 5 AM): Abhi post nahi hoga.", flush=True)
        return

    posted = load_posted()
    is_top_deals_slot = (event_name == "workflow_dispatch") or (hour in [6, 18] and now.minute < 35)

    all_candidates = []
    for ch in SOURCE_CHANNELS:
        all_candidates.extend(scrape_channel(ch))

    print(f"Kul {len(all_candidates)} candidate messages mile.", flush=True)

    valid_deals = []
    seen_texts = set()

    for d in all_candidates:
        if d["key"] in posted:
            continue
        if not is_top_deals_slot and d["discount"] < 50:
            continue

        text_sig = re.sub(r"\W+", "", d["text"].lower())[:50]
        if not text_sig or text_sig in seen_texts:
            continue

        seen_texts.add(text_sig)
        valid_deals.append(d)

    valid_deals.sort(key=lambda x: x["discount"], reverse=True)
    limit = 6 if is_top_deals_slot else 4
    selected = valid_deals[:limit]

    sent_count = asyncio.run(forward_to_converter(selected, posted, now))
    save_posted(posted)
    print(f"Kaam poora! Kul {sent_count} deals @{CONVERTER_BOT} ko bheji gayin.", flush=True)


if __name__ == "__main__":
    main()
