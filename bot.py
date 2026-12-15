import os
import re
import json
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


def format_unique_post(raw_text, discount):
    """Purane channel ke text ko clean karke unique style aur Buy Now ke saath sajana."""
    url_pattern = re.compile(r"(https?://\S+)")
    formatted_lines = []

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue

        l_low = line.lower()
        # Purane channel ke naam ya spam lines hatayein
        if any(w in l_low for w in ["join @", "subscribe", "telegram.me", "t.me/", "forwarded from", "share with"]):
            continue

        # Purane 'Link:' ya 'Buy:' shabdon ko saaf karein
        line = re.sub(r"^(?:link|buy\s*link|order\s*now|shop\s*now)\s*[:\-]\s*", "", line, flags=re.IGNORECASE).strip()

        # Agar line mein URL hai, to uske upar '🛒 Buy Now 👇' lagayein
        if url_pattern.search(line):
            parts = url_pattern.split(line)
            for part in parts:
                part = part.strip()
                if not part:
                    continue
                if url_pattern.match(part):
                    formatted_lines.append(f"🛒 Buy Now 👇\n{part}")
                else:
                    clean_label = part.rstrip(":- ")
                    if clean_label:
                        formatted_lines.append(f"✨ {clean_label}")
        else:
            formatted_lines.append(line)

    body = "\n".join(formatted_lines)

    # Top header discount ke hisab se
    if discount >= 70:
        header = f"🔥 MEGA LOOT ({discount}% OFF) 🔥"
    elif discount >= 50:
        header = f"⚡ SUPER DEAL ({discount}% OFF) ⚡"
    else:
        header = "🛍️ TRENDING OFFER ALERT 🛍️"

    footer = "⏳ Limited Time Stock — Jaldi Order Karein!"
    final_post = f"{header}\n\n{body}\n\n{footer}"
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

            # Original post ki photo URL nikalna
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
            unique_text = format_unique_post(raw_text, disc)

            if len(unique_text) < 35:
                continue

            deals.append({
                "key": unique_key,
                "channel": channel_username,
                "text": unique_text,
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
                    await client.send_message(bot_entity, d["text"], link_preview=True)

                posted[d["key"]] = {
                    "channel": d["channel"],
                    "time": now.isoformat(),
                    "discount": d["discount"],
                }
                sent_count += 1
                status_tag = "With Photo" if local_img else "Text Only"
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
