"""Official document, release and registry integrations."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin

from .http import FetchError
from .geography import BY_NAME
from .public_sources import FeedMarkup, NewsFeed, _decimal, _instant, _point, _rss_date, _xml, report
from .sources import _items, _source_url, _text


class GovInfoLaws:
    id = "govinfo-public-laws"
    name = "GovInfo United States Public Laws"
    category = "legislation"
    overlap = timedelta(days=7)
    seed_backfill = timedelta(days=30)
    window = timedelta(days=90)
    interval = timedelta(hours=4)
    origin = "https://www.govinfo.gov"

    def fetch(self, client, start, end):
        results = []
        for year in range(start.year, end.year + 1):
            index = f"{self.origin}/sitemap/PLAW_{year}_sitemap.xml"
            content = client.request_bytes(index, cache_seconds=3600, spacing=0.4)
            root = _xml(content, "urlset")
            for item in root.findall("{*}url"):
                source_url = item.findtext("{*}loc", "")
                modified = _instant(item.findtext("{*}lastmod", ""))
                if modified.date() < start.date():
                    continue
                match = re.fullmatch(r"https://www\.govinfo\.gov/app/details/(PLAW-(\d+)publ(\d+))", source_url)
                if match is None:
                    continue
                package, congress, law = match.groups()
                url = f"{self.origin}/metadata/pkg/{package}/mods.xml"
                metadata = _xml(client.request_bytes(url, cache_seconds=21600, spacing=0.4), "mods")
                enacted = metadata.findtext("{*}originInfo/{*}dateIssued", "")
                if not enacted:
                    raise FetchError("GovInfo public law metadata is missing its issue date")
                period = _instant(enacted)
                if not start.date() <= period.date() <= end.date():
                    continue
                titles = metadata.findall("{*}titleInfo")
                short = next((node.findtext("{*}title") for node in titles if node.get("type") == "alternative"), None)
                title = (short or metadata.findtext("{*}titleInfo/{*}title") or "").strip()
                label = f"Public Law {congress}-{law}"
                measures = tuple(dict.fromkeys(
                    f"{node.get('type')} {node.get('number')}"
                    for node in metadata.findall(".//{*}bill")
                    if node.get("congress") == congress and node.get("type") and node.get("number")
                ))[:6]
                entities = [("legislation", f"us:plaw:{congress}:{law}", label, "enacts", "GovInfo package ID")]
                entities.extend(("legislation", f"us:{congress}:{number}", number, "originated as", "GovInfo bill number")
                                for number in measures)
                summary = f"Congressional public law {congress}-{law} was issued on {period.date()}. {title}"
                if measures:
                    summary += f" GovInfo identifies the originating measure as {', '.join(measures)}."
                results.append(report(
                    self, package, f"{label} · {title}", summary, source_url, period,
                    {"package": package, "issued": enacted, "title": title, "measures": measures},
                    modified=modified, precision="date", countries=("US",), entities=tuple(entities),
                ))
        return results


class UnitedKingdomDiplomacy:
    id = "uk-fcdo"
    name = "UK Foreign, Commonwealth & Development Office"
    category = "global-affairs"
    overlap = timedelta(days=4)
    window = timedelta(days=14)
    interval = timedelta(hours=1)
    endpoint = "https://www.gov.uk/api/search.json"

    def fetch(self, client, start, end):
        results = []
        for offset in range(0, 500, 50):
            query = urlencode({
                "filter_content_store_document_type": "press_release",
                "filter_organisations": "foreign-commonwealth-development-office",
                "filter_public_timestamp": f"from:{start.date()},to:{end.date()}",
                "order": "public_timestamp", "count": 50, "start": offset,
            })
            payload = client.request(f"{self.endpoint}?{query}", cache_seconds=600, spacing=0.4)
            items = _items(payload, "results")
            for row in items:
                published = _instant(row["public_timestamp"])
                if not start.date() <= published.date() <= end.date():
                    continue
                path = row["link"]
                url = _source_url(urljoin("https://www.gov.uk", path), {"www.gov.uk"})
                headline = row["title"]
                excerpt = _text(row.get("description"), 420) or "The Foreign Office published this release."
                countries = tuple(dict.fromkeys(code for location in row.get("world_locations") or []
                                                 if isinstance(location, dict)
                                                 and isinstance(code := location.get("iso2"), str)
                                                 and re.fullmatch(r"[A-Z]{2}", code)))
                agency = ("agency", "gov.uk:f9fcf3fe-2751-4dca-97ca-becaeceb4b26", self.name,
                          "published by", "GOV.UK organisation content ID")
                results.append(report(
                    self, path if len(path) <= 192 else row["_id"][:192], headline, excerpt, url, published,
                    {"title": headline, "excerpt": excerpt, "url": url, "public_timestamp": row["public_timestamp"],
                     "locations": countries}, countries=countries, entities=(agency,),
                ))
            if offset + len(items) >= int(payload.get("total", 0)):
                return results
            if not items:
                raise FetchError("GOV.UK diplomacy pagination ended before the reported total")
        raise FetchError("GOV.UK diplomacy response exceeded the bounded page count")


class SecDisclosures:
    id = "sec-corporate-filings"
    name = "SEC EDGAR Corporate Disclosures"
    category = "markets"
    overlap = timedelta(days=5)
    window = timedelta(days=90)
    interval = timedelta(hours=4)
    companies = ("0000320193", "0000789019", "0001018724", "0001652044", "0001318605", "0000093410")
    forms = {"8-K", "10-K", "10-Q", "20-F", "6-K"}
    origin = "https://data.sec.gov/submissions"

    def __init__(self, contact: str):
        self.user_agent = f"PhantomStrike public filings contact {contact}"

    def fetch(self, client, start, end):
        results = []
        for cik in self.companies:
            company = client.request(f"{self.origin}/CIK{cik}.json", spacing=0.5, cache_seconds=3600,
                                     user_agent=self.user_agent)
            filings = company["filings"]
            records = [filings["recent"]]
            for item in filings.get("files", []):
                if str(start.date()) <= item["filingTo"] and item["filingFrom"] <= str(end.date()):
                    name = item["name"]
                    if not re.fullmatch(r"CIK\d{10}-submissions-\d+\.json", name):
                        raise FetchError("Unexpected SEC historical submissions filename")
                    records.append(client.request(f"{self.origin}/{name}", spacing=0.5, cache_seconds=21600,
                                                  user_agent=self.user_agent))
            for block in records:
                for accession, kind, day, document, description in zip(
                    block["accessionNumber"], block["form"], block["filingDate"], block["primaryDocument"],
                    block["primaryDocDescription"], strict=True,
                ):
                    if kind not in self.forms or not str(start.date()) <= day <= str(end.date()):
                        continue
                    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
                        raise FetchError("Invalid SEC accession number")
                    if not re.fullmatch(r"[A-Za-z0-9_.-]+", document) or document in {".", ".."}:
                        continue
                    name = company["name"]
                    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"
                    summary = f"{name} filed SEC Form {kind} on {day}, accession {accession}."
                    if description:
                        summary += f" SEC document description: {_text(description, 200)}."
                    entity = ("company", f"sec:cik:{cik}", name, "filed by", "SEC Central Index Key")
                    results.append(report(
                        self, accession, f"{name} filed Form {kind}", summary, url, _instant(day),
                        {"accession": accession, "form": kind, "filing_date": day, "company": name, "cik": cik,
                         "document": document}, precision="date", entities=(entity,),
                    ))
        return results


class UsgsPublications:
    id = "usgs-publications"
    name = "USGS Publications Warehouse"
    category = "science"
    endpoint = "https://pubs.usgs.gov/pubs-services/publication/"
    latest_snapshot = True
    interval = timedelta(hours=2)
    overlap = timedelta(days=10)
    seed_backfill = overlap

    def fetch(self, client, start, end):
        payload = client.request(f"{self.endpoint}?page_number=1&page_size=30", cache_seconds=1800)
        output = []
        for row in _items(payload, "records"):
            if not row.get("displayToPublicDate"):
                continue
            published = _instant(row["displayToPublicDate"])
            modified = _instant(row.get("lastModifiedDate") or row["displayToPublicDate"])
            if published > end or max(published, modified) < start:
                continue
            title = row["title"]
            abstract = _text(" ".join(FeedMarkup(row.get("docAbstract") or "").parts), 360)
            url = f"https://pubs.usgs.gov/publication/{row['indexId']}"
            output.append(report(
                self, str(row["id"]), title, abstract or "USGS posted this publication record.",
                url, published, {"id": row["id"], "title": title, "abstract": abstract, "doi": row.get("doi")},
                modified=modified,
            ))
        return output


class NasaResearch:
    id = "nasa-ntrs"
    name = "NASA Technical Reports Server"
    category = "science"
    endpoint = "https://ntrs.nasa.gov/api/citations/search?size=30&sort=created,desc"
    latest_snapshot = True
    interval = timedelta(hours=2)
    overlap = timedelta(days=21)
    seed_backfill = overlap

    def fetch(self, client, start, end):
        output = []
        for row in _items(client.request(self.endpoint, cache_seconds=1800), "results"):
            if row.get("distribution") != "PUBLIC" or not row.get("created"):
                continue
            published = _instant(row["created"])
            if not start <= published <= end:
                continue
            title = row["title"]
            document_type = row.get("stiType", "document").replace("_", " ").lower()
            body = _text(" ".join(FeedMarkup(row.get("abstract") or "").parts), 330)
            report_id = str(row["id"])
            output.append(report(
                self, report_id, title,
                f"NASA NTRS indexed this public {document_type}." + (f" {body}" if body else ""),
                f"https://ntrs.nasa.gov/citations/{report_id}", published,
                {"id": report_id, "title": title, "abstract": body, "type": document_type},
            ))
        return output


class SmithsonianVolcanoes:
    id = "smithsonian-volcanoes"
    name = "Smithsonian Global Volcanism Program"
    category = "environment"
    endpoint = "https://volcano.si.edu/news/WeeklyVolcanoRSS.xml"
    latest_snapshot = True
    interval = timedelta(hours=3)
    seed_backfill = timedelta(days=14)
    overlap = seed_backfill

    def fetch(self, client, start, end):
        root = _xml(client.request_bytes(self.endpoint, cache_seconds=3600), "rss")
        output = []
        for row in root.findall("./channel/item"):
            published = _rss_date(row.findtext("pubDate", ""))
            if not start <= published <= end:
                continue
            title = row.findtext("title") or ""
            guid = _source_url(row.findtext("guid") or "", {"volcano.si.edu"})
            summary = _text(" ".join(FeedMarkup(row.findtext("description") or "").parts), 350)
            coords = row.findtext("{http://www.georss.org/georss}point", "").split()
            location = None
            if len(coords) == 2:
                latitude, longitude = map(float, coords)
                location = _point(title.split(" - ", 1)[0],
                                  {"type": "Point", "coordinates": [longitude, latitude]}, "regional")
            external_id = f"{guid.rsplit('#', 1)[-1]}:{published.date()}"
            place = re.search(r"\(([^()]+)\)\s+- Report", title)
            code = BY_NAME.get(place[1].casefold()) if place else None
            output.append(report(self, external_id, title, summary, guid, published,
                                 {"guid": guid, "title": title, "summary": summary, "point": coords, "country": code},
                                 location=location, countries=(code,) if code else ()))
        return output


class NoaaSpaceWeather:
    id = "noaa-space-weather"
    name = "NOAA Space Weather Prediction Center"
    category = "environment"
    endpoint = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"
    latest_snapshot = True
    overlap = timedelta(days=2)
    interval = timedelta(hours=1)

    def fetch(self, client, start, end):
        data = client.json(self.endpoint, cache_seconds=900)
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            raise FetchError("SWPC Kp product did not return observations")
        results = []
        for row in data:
            at = _instant(row["time_tag"])
            kp = _decimal(str(row["Kp"]))
            if not start <= at <= end or kp < Decimal("4"):
                continue
            results.append(report(
                self, row["time_tag"], f"NOAA planetary Kp reached {kp:g}",
                f"NOAA's three-hour planetary Kp estimate was {kp:g} for the interval labeled {at.isoformat()}.",
                self.endpoint, at, row, precision="event-time",
                entities=(("indicator", "noaa:swpc:kp", "Planetary Kp index", "measures", "Kp product"),),
            ))
        return results


class UsaSpendingContracts:
    id = "usaspending-contracts"
    name = "USAspending Federal Contract Actions"
    category = "spending"
    interval = timedelta(hours=4)
    overlap = timedelta(days=10)
    window = timedelta(days=7)
    endpoint = "https://api.usaspending.gov/api/v2/search/spending_by_transaction/"
    minimum = 10_000_000
    first_day = "2007-10-01"
    fields = ["Award ID", "Recipient Name", "Transaction Amount", "Awarding Agency", "Action Date",
              "generated_internal_id", "internal_id", "awarding_agency_id", "recipient_id"]

    def fetch(self, client, start, end):
        results = []
        if str(end.date()) < self.first_day:
            return results
        filters = {
            "time_period": [{"start_date": max(str(start.date()), self.first_day), "end_date": str(end.date())}],
            "award_type_codes": ["A", "B", "C", "D"],
            "award_amounts": [{"lower_bound": self.minimum}],
        }
        for page in range(1, 21):
            payload = client.request(self.endpoint, data={
                "filters": filters, "fields": self.fields, "page": page, "limit": 100,
                "sort": "Transaction Amount", "order": "desc",
            }, cache_seconds=1800, spacing=0.4)
            for row in _items(payload, "results"):
                raw = row.get("Transaction Amount")
                if raw is None:
                    continue
                amount = _decimal(str(raw))
                if amount < self.minimum:
                    return results
                identifier = str(row["internal_id"])
                award = row["generated_internal_id"]
                if not re.fullmatch(r"[A-Za-z0-9_-]+", award):
                    raise FetchError("USAspending returned an invalid contract identifier")
                name = row.get("Recipient Name") or "Recipient unavailable"
                agency = row.get("Awarding Agency") or "Awarding agency unavailable"
                award_id = row["Award ID"]
                day = row["Action Date"]
                links = (
                    ("contract", f"usa:{award}", award_id, "acts on", "USAspending generated award identifier"),
                    ("agency", str(row.get("awarding_agency_id") or ""), agency, "awarded by", "USAspending awarding agency ID"),
                    ("company", str(row.get("recipient_id") or ""), name, "awarded to", "USAspending recipient ID"),
                )
                url = f"https://www.usaspending.gov/award/{award}"
                results.append(report(
                    self, identifier, f"{agency} recorded a ${amount:,.0f} contract action",
                    f"USAspending records a ${amount:,.2f} federal contract action dated {day} "
                    f"for award {award_id}. Recipient: {name}. Awarding agency: {agency}.",
                    url, _instant(day), row, precision="date", entities=links,
                ))
            if not payload.get("page_metadata", {}).get("hasNext"):
                return results
        raise FetchError("USAspending contract window exceeded the bounded page count")


class FederalReserveMonetary:
    id = "fed-monetary"
    name = "Federal Reserve Monetary Policy Releases"
    category = "economics"
    interval = timedelta(hours=2)
    overlap = timedelta(days=7)
    window = timedelta(days=60)
    calendars = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    endpoint = "https://www.federalreserve.gov/feeds/press_monetary.xml"
    archive_note = "FOMC calendar HTML links for years listed in the calendar"

    def fetch(self, client, start, end):
        live = NewsFeed(self.id, self.name, self.category, self.endpoint).fetch(client, start, end)
        archived = self.fetch_archive(client, start, end)
        return list({item.draft.id: item for item in [*archived, *live]}.values())

    def fetch_archive(self, client, start, end):
        calendar = FeedMarkup(client.request_bytes(self.calendars, cache_seconds=21600).decode("utf-8-sig"))
        found = {}
        available = set()
        for path in calendar.links:
            matches = re.fullmatch(r"/newsevents/pressreleases/monetary(\d{4})(\d{2})(\d{2})([a-z]\d?)\.htm", path)
            if matches is None:
                continue
            year, month, day, suffix = matches.groups()
            available.add(int(year))
            period = _instant(f"{year}-{month}-{day}")
            if not start.date() <= period.date() <= end.date():
                continue
            url = urljoin(self.calendars, path)
            label = {
                "a": "FOMC statement", "a1": "FOMC implementation note",
                "b": "FOMC monetary policy release",
            }.get(suffix, "Federal Reserve monetary policy release")
            headline = f"{label} on {period.date()}"
            found[url] = report(
                self, url, headline, "The Federal Reserve's FOMC calendar links this monetary policy release.",
                url, period, {"url": url, "date": str(period.date()), "kind": label},
                precision="date", countries=("US",),
            )
        if not available or end.year < min(available):
            raise FetchError("Requested years precede this FOMC calendar's release links")
        return list(found.values())


class EiaArchiveIndex(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.entries = []
        self._date = ""
        self._link = None
        self._headline = []
        self._reading_date = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "span" and attrs.get("class") == "date":
            self._date = ""
            self._reading_date = True
        link = attrs.get("href") or ""
        if tag == "a" and re.fullmatch(r"(?:\./)?detail\.php\?id=\d+", link):
            self._link = link
            self._headline = []

    def handle_data(self, text):
        if self._reading_date:
            self._date += text
        if self._link:
            self._headline.append(text)

    def handle_endtag(self, tag):
        if tag == "span" and self._reading_date:
            self._reading_date = False
        if tag == "a" and self._link:
            self.entries.append((self._date.strip(), self._link, " ".join(self._headline).strip()))
            self._link = None


class EiaTodayEnergy:
    id = "eia-today"
    name = "U.S. Energy Information Administration"
    category = "infrastructure"
    endpoint = "https://www.eia.gov/rss/todayinenergy.xml"
    archive = "https://www.eia.gov/todayinenergy/archive.php"
    overlap = timedelta(days=2)
    window = timedelta(days=90)
    first_year = 2011

    def fetch(self, client, start, end):
        latest = NewsFeed(self.id, self.name, self.category, self.endpoint).fetch(client, start, end)
        past = self.fetch_archive(client, start, end)
        return list({record.draft.id: record for record in [*past, *latest]}.values())

    def fetch_archive(self, client, start, end):
        results = []
        for year in range(max(start.year, self.first_year), end.year + 1):
            html = client.request_bytes(f"{self.archive}?my={year}", spacing=0.4, cache_seconds=3600)
            index = EiaArchiveIndex(html.decode("utf-8", errors="replace"))
            if not index.entries:
                raise FetchError("EIA Today in Energy archive has no identifiable story links")
            for raw_date, link, title in index.entries:
                period = datetime.strptime(raw_date, "%B %d, %Y").replace(tzinfo=UTC)
                if period.year != year or not start.date() <= period.date() <= end.date():
                    continue
                url = _source_url(urljoin(self.archive, link), {"www.eia.gov"})
                results.append(report(self, url, title, "EIA lists this article in its Today in Energy archive.",
                                      url, period, {"title": title, "date": str(period.date()), "url": url},
                                      precision="date"))
        return results
