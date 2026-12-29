import base64, datetime as dt, hashlib, json, pathlib, re, sys
from urllib.parse import urljoin
import anthropic, requests
from bs4 import BeautifulSoup

PAGE = "https://www.avonworth.k12.pa.us/departments/food-service/cafeteria-menus"
LINK = re.compile(r"Primary/Elementary Lunch Menu\s+([A-Za-z]+)\s+(\d{4})", re.I)
OUT = pathlib.Path("menu.json")
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
PROMPT = """This is a school lunch calendar for {month}. Return ONLY JSON:
{{"days":[{{"date":"YYYY-MM-DD","main":"...","grab":"...","veg":["..."],"note":""}}]}}
One object per date that has lunch. main = Main Entree row, grab = Grab-n-Go row,
veg = Veggie Choice row, note = a special day heading such as "Happy Birthday Day!".
Ignore breakfast, fruit, milk and ice cream. Read each day's column carefully.
Copy food names as written, expanding "w/" to "with". Never invent items."""

def get(url):
    r = requests.get(url, headers=UA, timeout=60)
    r.raise_for_status()
    return r

def fetch_pdf(url):
    r = get(url)
    if r.content.startswith(b"%PDF"):
        return r.content
    m = re.search(r'https?://[^"\'\s]+\.pdf', r.text)  # viewer page fallback
    if not m:
        sys.exit(f"No PDF found at {url}")
    return get(m.group(0)).content

def extract(pdf, month):
    msg = anthropic.Anthropic().messages.create(
        model="claude-sonnet-5-6", max_tokens=8000,
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                            "data": base64.b64encode(pdf).decode()}},
            {"type": "text", "text": PROMPT.format(month=month)}]}])
    text = "".join(b.text for b in msg.content if b.type == "text")
    return json.loads(text[text.index("{"):text.rindex("}") + 1])["days"]

def validate(days, key):
    dates = [d["date"] for d in days]
    assert len(days) >= 8, f"only {len(days)} days found"
    assert len(dates) == len(set(dates)), "duplicate dates"
    for d in days:
        assert d["date"].startswith(key), f"wrong month: {d['date']}"
        assert dt.date.fromisoformat(d["date"]).weekday() < 5, f"weekend: {d['date']}"
        assert d["main"] and d["grab"] and d["veg"], f"empty field: {d['date']}"

data = json.loads(OUT.read_text()) if OUT.exists() else {"days": [], "sources": {}}
links = [(a, LINK.search(a.get_text(" ", strip=True)))
         for a in BeautifulSoup(get(PAGE).text, "html.parser").find_all("a", href=True)]
links = [(a, m) for a, m in links if m]
if not links:
    sys.exit("Menu link not found: the page or link wording changed")

for a, m in links:
    month = f"{m[1].title()} {m[2]}"
    key = dt.datetime.strptime(month, "%B %Y").strftime("%Y-%m")
    pdf = fetch_pdf(urljoin(PAGE, a["href"]))
    digest = hashlib.sha256(pdf).hexdigest()
    if data["sources"].get(key) == digest:
        continue
    days = extract(pdf, month)
    validate(days, key)  # on failure the old menu.json stays in place
    data["days"] = sorted([d for d in data["days"] if not d["date"].startswith(key)] + days,
                          key=lambda d: d["date"])
    data["sources"][key] = digest
    print("Updated", month)

cutoff = (dt.date.today() - dt.timedelta(days=14)).isoformat()
data["days"] = [d for d in data["days"] if d["date"] >= cutoff]
OUT.write_text(json.dumps(data, indent=1))
