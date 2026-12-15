import os
import re
import io
import json
import time
import asyncio
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse, parse_qs
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw
from telethon import TelegramClient
from telethon.sessions import StringSession

# --- Configuration ---
API_ID = int(os.environ.get("TG_API_ID", "0").strip())
API_HASH = os.environ.get("TG_API_HASH", "").strip()
SESSION_STR = os.environ.get("TG_SESSION", "").strip()
CONVERTER_BOT = "ekconverter9bot"

# कुल 18 सक्रिय डील चैनल (12 पुराने + 6 नए बैकअप/लूट चैनल)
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
    "DealsOfTheDayIndia",
    "Flipkart_Amazon_Loot_Deals",
    "lootdealsapp",
    "CrazyHiddenDeals",
    "ShoppingSecretDeals",
    "OnlineLootDealsIndia",
]

DB_FILE = "posted.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9",
}


def get_ist_now():
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def get_next_peak_label_hindi(hour):
    """अगले मुख्य (Peak) स्लॉट का समय हिंदी में बताना।"""
    if hour < 6:
        return "सुबह 6:00 AM"
    elif hour < 13:
        return "दोपहर 1:00 PM"
    elif hour < 18:
        return "शाम 6:00 PM"
    else:
        return "कल सुबह 6:00 AM (रात 11:00 PM से सुबह 5:00 AM तक बंद रहेगा)"


def fetch_with_retry(url, timeout=10, allow_redirects=True, retries=2):
    """नेटवर्क रुकावट होने पर 2 बार दोबारा कोशिश करना।"""
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=allow_redirects)
            return resp
        except Exception:
            if attempt < retries:
                time.sleep(1.5)
    return None


def load_and_cleanup_posted(now):
    """posted.json लोड करें और 30 दिन से पुराने रिकॉर्ड अपने आप हटाएं।"""
    data = {}
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, dict):
                    data = raw
        except Exception:
            data = {}

    cleaned = {}
    cutoff = now - timedelta(days=30)
    removed_count = 0

    for pid, meta in data.items():
        if not isinstance(meta, dict) or "time" not in meta:
            removed_count += 1
            continue
        try:
            post_time = datetime.fromisoformat(meta["time"])
            if post_time.tzinfo is None:
                post_time = post_time.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
            if post_time >= cutoff:
                cleaned[pid] = meta
            else:
                removed_count += 1
        except Exception:
            cleaned[pid] = meta

    if removed_count > 0:
        print(f"Auto-Cleanup: {removed_count} purane (30+ days) records hataye gaye.", flush=True)
    return cleaned


def save_posted(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def extract_product_id(final_url):
    u = final_url.lower()
    m_amz = re.search(r"/(?:dp|gp/product)/([a-z0-9]{10})", u)
    if m_amz:
        return f"amz_{m_amz.group(1)}"

    parsed = urlparse(final_url)
    qs = parse_qs(parsed.query)
    if "pid" in qs and qs["pid"]:
        return f"fk_{qs['pid'][0].lower()}"
    m_fk = re.search(r"/p/(itm[a-z0-9]+)", u)
    if m_fk:
        return f"fk_{m_fk.group(1)}"

    m_myn = re.search(r"/(\d{6,12})/buy", u)
    if m_myn:
        return f"myn_{m_myn.group(1)}"

    clean_path = f"{parsed.netloc}{parsed.path}".rstrip("/")
    return f"url_{clean_path[:80]}"


def is_brand_logo_image(img_url, pil_img):
    low_u = img_url.lower()
    bad_keywords = [
        "logo", "icon", "placeholder", "linkredirect", "myntra-logo",
        "amazon_logo", "flipkart-logo", "default", "share-image", "og_image",
        "static-assets", "promotional", "banner-default"
    ]
    if any(k in low_u for k in bad_keywords):
        return True

    w, h = pil_img.size
    if w < 180 or h < 180:
        return True

    rgb = pil_img.convert("RGB").resize((60, 60))
    pixels = list(rgb.getdata())
    white_or_flat = sum(1 for r, g, b in pixels if (r > 242 and g > 242 and b > 242))
    if (white_or_flat / len(pixels)) > 0.86:
        return True

    return False


def remove_white_bg_clean(pil_img):
    """सफ़ेद बैकग्राउंड हटा कर हल्के ग्रे स्टूडियो कार्ड पर प्रोडक्ट लगाना।"""
    rgba = pil_img.convert("RGBA")
    datas = rgba.getdata()
    new_data = []
    for r, g, b, a in datas:
        if r > 238 and g > 238 and b > 238:
            new_data.append((255, 255, 255, 0))
        else:
            new_data.append((r, g, b, a))
    rgba.putdata(new_data)

    bg = Image.new("RGBA", rgba.size, (241, 244, 249, 255))
    bg.alpha_composite(rgba)
    return bg.convert("RGB")


def fetch_valid_product_image(img_url):
    if not img_url:
        return None
    r = fetch_with_retry(img_url, timeout=8, retries=1)
    if r and r.status_code == 200 and len(r.content) > 2500:
        try:
            im = Image.open(io.BytesIO(r.content))
            if not is_brand_logo_image(img_url, im):
                return remove_white_bg_clean(im)
        except Exception:
            pass
    return None


def inspect_product_link(short_url):
    info = {
        "final_url": short_url,
        "product_id": None,
        "page_price": None,
        "page_image": None,
        "store": "Online",
    }
    resp = fetch_with_retry(short_url, timeout=8, allow_redirects=True, retries=1)
    if not resp:
        info["product_id"] = extract_product_id(short_url)
        return info

    try:
        final_url = resp.url
        info["final_url"] = final_url
        info["product_id"] = extract_product_id(final_url)

        low_u = final_url.lower()
        if "amazon." in low_u:
            info["store"] = "Amazon"
        elif "flipkart." in low_u:
            info["store"] = "Flipkart"
        elif "myntra." in low_u:
            info["store"] = "Myntra"

        is_product_page = any(x in low_u for x in ["/dp/", "/gp/product/", "/p/itm", "pid=", "/buy"])
        if resp.status_code == 200 and len(resp.text) > 1000 and is_product_page:
            soup = BeautifulSoup(resp.text, "html.parser")
            og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
            if og_img and og_img.get("content"):
                cand = og_img["content"].strip()
                if cand.startswith("http"):
                    info["page_image"] = cand

            price_meta = soup.find("meta", property="product:price:amount") or soup.find("meta", property="og:price:amount")
            if price_meta and price_meta.get("content"):
                try:
                    info["page_price"] = int(float(price_meta["content"].replace(",", "")))
                except Exception:
                    pass
    except Exception:
        info["product_id"] = extract_product_id(short_url)

    return info


def build_clean_collage(images_list, store, discount):
    valid_imgs = [im for im in images_list if im is not None][:4]
    if not valid_imgs:
        return None

    out_path = "temp_deal_card.jpg"

    if len(valid_imgs) == 1:
        im = valid_imgs[0]
        im.thumbnail((900, 900))
        canvas = Image.new("RGB", (im.width + 44, im.height + 44), (241, 244, 249))
        canvas.paste(im, (22, 22))
        canvas.save(out_path, "JPEG", quality=90)
        return out_path

    cell = 440
    gap = 18
    cols = 2
    rows = 1 if len(valid_imgs) == 2 else 2
    W = cols * cell + (cols + 1) * gap
    H = rows * cell + (rows + 1) * gap + 70

    canvas = Image.new("RGB", (W, H), (235, 240, 247))
    draw = ImageDraw.Draw(canvas)

    draw.rectangle([0, 0, W, 62], fill=(22, 27, 34))
    badge = f"{store.upper()} TOP PICKS" + (f"  |  UPTO {discount}% OFF" if discount >= 50 else "")
    draw.text((24, 22), badge, fill=(255, 255, 255))

    for idx, im in enumerate(valid_imgs):
        r = idx // cols
        c = idx % cols
        x = gap + c * (cell + gap)
        y = 62 + gap + r * (cell + gap)

        draw.rounded_rectangle([x, y, x + cell, y + cell], radius=16, fill=(241, 244, 249), outline=(215, 222, 232), width=2)
        thumb = im.copy()
        thumb.thumbnail((cell - 28, cell - 28))
        px = x + (cell - thumb.width) // 2
        py = y + (cell - thumb.height) // 2
        canvas.paste(thumb, (px, py))

    canvas.save(out_path, "JPEG", quality=90)
    return out_path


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

    if disc == 0:
        low_t = text.lower()
        if any(w in low_t for w in ["loot", "under 99", "under 149", "under 199", "under 299", "under ₹", "price drop", "steal deal"]):
            disc = 55

    return current_price, disc


def build_human_caption(raw_text, store, discount):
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

        if not url_pattern.search(curr) and url_pattern.match(nxt) and len(curr) <= 35:
            label = curr.rstrip(":- ").strip()
            body.append(f"\n▪ {label}\n{nxt}")
            i += 2
            continue

        if url_pattern.search(curr):
            parts = url_pattern.split(curr)
            for p in parts:
                p = p.strip()
                if not p:
                    continue
                if url_pattern.match(p):
                    body.append(f"👇 {p}")
                else:
                    lbl = p.rstrip(":- ").strip()
                    if lbl:
                        body.append(f"\n▪ {lbl}")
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

    formatted_body = "\n".join(body).strip()
    return f"{head}\n\n{formatted_body}\n\n💡 {tail}"


def scrape_channel(channel_username):
    url = f"https://t.me/s/{channel_username}"
    deals = []
    resp = fetch_with_retry(url, timeout=10, retries=2)
    if not resp or resp.status_code != 200:
        return deals, False

    try:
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

            if not links:
                continue

            tg_imgs = []
            for pw in msg.find_all("a", class_="tgme_widget_message_photo_wrap"):
                if pw.get("style"):
                    m = re.search(r"url\(['\"]?(https?://[^'\")]+)['\"]?\)", pw["style"])
                    if m:
                        tg_imgs.append(m.group(1))

            text_price, disc = extract_price_and_discount(raw_text)

            deals.append({
                "channel": channel_username,
                "raw_text": raw_text,
                "links": links[:4],
                "text_price": text_price,
                "discount": disc,
                "tg_images": tg_imgs[:4],
            })
    except Exception as e:
        print(f"Channel error ({channel_username}): {e}", flush=True)
    return deals, True


async def forward_to_converter(selected_deals, posted, now, send_status_report, failed_channels):
    sent_count = 0
    async with TelegramClient(StringSession(SESSION_STR), API_ID, API_HASH) as client:
        bot_entity = await client.get_entity(CONVERTER_BOT)

        for idx, d in enumerate(selected_deals, start=1):
            card_path = d["card_path"]
            converted = False

            for attempt in range(1, 3):
                try:
                    async with client.conversation(bot_entity, timeout=35) as conv:
                        if card_path and os.path.exists(card_path):
                            await conv.send_file(card_path, caption=d["caption"][:950])
                        else:
                            await conv.send_message(d["caption"][:950], link_preview=False)

                        img_status = "With Clean Card" if card_path else "Clean Text"
                        print(f"[{idx}/{len(selected_deals)}] Try {attempt} ({img_status} | {d['store']}): Bot ke reply ka intezar...", flush=True)

                        await conv.get_response()
                        print(f"[{idx}/{len(selected_deals)}] Bot ne reply de diya!", flush=True)
                        converted = True
                        break
                except asyncio.TimeoutError:
                    print(f"[{idx}/{len(selected_deals)}] Timeout (35s) on try {attempt}.", flush=True)
                    await asyncio.sleep(3)
                except Exception as e:
                    print(f"Send error: {e}", flush=True)
                    break

            if converted:
                posted[d["product_id"]] = {
                    "price": d["final_price"],
                    "store": d["store"],
                    "time": now.isoformat(),
                }
                sent_count += 1
                await asyncio.sleep(2)

            if card_path and os.path.exists(card_path):
                os.remove(card_path)

        # Saved Messages में पूरी तरह हिंदी में समय और रिपोर्ट भेजना
        if send_status_report:
            next_peak = get_next_peak_label_hindi(now.hour)
            total_ch = len(SOURCE_CHANNELS)
            active_ch = total_ch - len(failed_channels)
            health_note = (
                f"\n⚠️ बंद/धीमे चैनल ({len(failed_channels)}): {', '.join(failed_channels)}"
                if failed_channels
                else f"\n🟢 सभी {total_ch} सोर्स चैनल सही चल रहे हैं"
            )
            report_msg = (
                f"🤖 **डील्स बॉट ऑटो-रिपोर्ट**\n"
                f"🕒 चलने का समय: {now.strftime('%d %b, %I:%M %p')}\n"
                f"✅ इस बार भेजी गई डील्स: **{sent_count}**\n"
                f"📦 कुल सेव किए गए प्रोडक्ट्स: **{len(posted)}**\n"
                f"📡 सक्रिय चैनल: **{active_ch}/{total_ch}**\n"
                f"⏭️ अगला मुख्य (Peak) समय: **{next_peak}**"
                f"{health_note}\n"
                f"_(बाकी समय हर 30 मिनट में सुबह 5:00 AM से रात 10:30 PM तक अपने आप चलता रहेगा)_"
            )
            try:
                await client.send_message("me", report_msg)
            except Exception as e:
                print(f"Saved Messages report error: {e}", flush=True)

    return sent_count


def main():
    if not API_ID or not API_HASH or not SESSION_STR:
        print("Error: TG_API_ID, TG_API_HASH ya TG_SESSION missing hai!", flush=True)
        return

    now = get_ist_now()
    hour = now.hour
    manual_override = os.environ.get("MANUAL_OVERRIDE", "false").strip().lower() == "true"
    print(f"Bot chalu hua (IST): {now.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    # रात 11:00 PM से सुबह 4:59 AM तक cron-job.org या शेड्यूल ट्रिगर पर पूरी तरह बंद रहेगा
    if not manual_override and (hour >= 23 or hour < 5):
        print("Night mode (11 PM - 5 AM): Band hai.", flush=True)
        return

    posted = load_and_cleanup_posted(now)

    is_peak_slot = manual_override or (hour in [6, 13, 18] and now.minute < 35)
    min_discount = 50 if is_peak_slot else 60
    max_posts = 6 if is_peak_slot else 2

    all_candidates = []
    failed_channels = []
    for ch in SOURCE_CHANNELS:
        ch_deals, ok = scrape_channel(ch)
        if not ok:
            failed_channels.append(ch)
        all_candidates.extend(ch_deals)

    all_candidates.sort(key=lambda x: x["discount"], reverse=True)

    verified_deals = []
    seen_ids_this_run = set()

    for item in all_candidates:
        if len(verified_deals) >= max_posts:
            break
        if item["discount"] < min_discount:
            continue

        primary_info = inspect_product_link(item["links"][0])
        pid = primary_info["product_id"]
        if not pid or pid in seen_ids_this_run:
            continue

        current_price = primary_info["page_price"] or item["text_price"] or 0

        if pid in posted and isinstance(posted[pid], dict):
            old_price = posted[pid].get("price", 0)
            if old_price and current_price and current_price <= (old_price * 0.5):
                print(f"Big Price Drop! {pid}: Purana ₹{old_price} -> Naya ₹{current_price}", flush=True)
            else:
                continue

        pil_images = []
        for u in item["tg_images"]:
            im = fetch_valid_product_image(u)
            if im:
                pil_images.append(im)

        if not pil_images:
            if primary_info["page_image"]:
                im = fetch_valid_product_image(primary_info["page_image"])
                if im:
                    pil_images.append(im)
            for extra_link in item["links"][1:4]:
                if len(pil_images) >= 4:
                    break
                                ext_info = inspect_product_link(extra_link)
                if ext_info["page_image"]:
                    im = fetch_valid_product_image(ext_info["page_image"])
                    if im:
                        pil_images.append(im)

        card_path = build_clean_collage(pil_images, primary_info["store"], item["discount"])
        caption = build_human_caption(item["raw_text"], primary_info["store"], item["discount"])

        seen_ids_this_run.add(pid)
        verified_deals.append({
            "product_id": pid,
            "final_price": current_price,
            "store": primary_info["store"],
            "card_path": card_path,
            "caption": caption,
        })

    sent_count = asyncio.run(forward_to_converter(verified_deals, posted, now, is_peak_slot, failed_channels))
    save_posted(posted)
    print(f"Kaam poora! Kul {sent_count} unique deals bheji gayin.", flush=True)


if __name__ == "__main__":
    main()
    
