"""Historical official series with explicit observation dates."""

from __future__ import annotations

import calendar
import csv
import json
import re
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urlencode

from .http import FetchError
from .public_sources import _decimal, _instant, _month_ends, report
from .sources import _items


def indicator(key: str, label: str):
    return ("indicator", key, label, "measures", "official series code")


class WorldBankIndicators:
    id = "world-bank-indicators"
    name = "World Bank World Development Indicators"
    category = "economics"
    interval = timedelta(hours=24)
    overlap = timedelta(days=760)
    seed_backfill = overlap
    window = timedelta(days=760)
    endpoint = "https://api.worldbank.org/v2"
    countries = "US;CN;DE;IN;GB;JP;BR;ZA"
    series = {"NY.GDP.MKTP.KD.ZG": "real GDP growth", "FP.CPI.TOTL.ZG": "consumer price inflation"}

    def fetch(self, client, start, end):
        output = []
        for key, label in self.series.items():
            url = f"{self.endpoint}/country/{self.countries}/indicator/{key}"
            data = client.json(f"{url}?{urlencode({'format': 'json', 'date': f'{start.year}:{end.year}', 'per_page': 100})}",
                               cache_seconds=21600, spacing=0.3)
            if not isinstance(data, list) or len(data) != 2 or not isinstance(data[0], dict):
                raise FetchError("Expected a World Bank data response")
            metadata, rows = data
            if int(metadata.get("pages", 0)) > 1:
                raise FetchError("World Bank observation window exceeded its page")
            if rows is None:
                continue
            modified = _instant(metadata["lastupdated"]) if metadata.get("lastupdated") else None
            for row in rows:
                country, code, year = row["country"]["value"], row["country"]["id"], int(row["date"])
                period = date(year, 12, 31)
                if row["value"] is None or not start.date() <= period <= end.date():
                    continue
                value = _decimal(str(row["value"]))
                reference = f"{self.endpoint}/country/{code}/indicator/{key}?format=json&date={year}"
                output.append(report(
                    self, f"{code}:{key}:{year}", f"{country} {label} in {year}",
                    f"World Bank reports {label} of {value:.2f}% for {country} in {year}.",
                    reference, _instant(str(period)), row, precision="observation-date",
                    modified=modified, countries=(code,), entities=(indicator(key, label),),
                ))
        return output


class ComtradeExports:
    id = "un-comtrade"
    name = "UN Statistics Division Comtrade"
    category = "trade"
    interval = timedelta(hours=24)
    overlap = timedelta(days=760)
    seed_backfill = overlap
    window = timedelta(days=760)
    endpoint = "https://comtradeapi.un.org/public/v1/preview/C/A/HS"
    reporters = {"842": ("US", "United States"), "156": ("CN", "China"), "276": ("DE", "Germany")}

    def fetch(self, client, start, end):
        results = []
        for year in range(start.year, end.year + 1):
            period = date(year, 12, 31)
            if not start.date() <= period <= end.date():
                continue
            for reporter, (code, label) in self.reporters.items():
                query = urlencode({"period": year, "reporterCode": reporter, "cmdCode": "TOTAL",
                                   "flowCode": "X", "partnerCode": 0})
                url = f"{self.endpoint}?{query}"
                rows = _items(client.request(url, spacing=0.4, cache_seconds=21600), "data")
                for row in rows:
                    if (row.get("cmdCode") != "TOTAL" or row.get("partnerCode") != 0
                            or row.get("primaryValue") is None or row.get("flowCode") != "X"):
                        continue
                    value = _decimal(str(row["primaryValue"]))
                    results.append(report(
                        self, f"{reporter}:X:{year}", f"{label} merchandise exports in {year}",
                        f"UN Comtrade records {label} merchandise exports to all partners of ${value:,.0f} in {year}.",
                        url, _instant(str(period)), row, precision="observation-date", countries=(code,),
                        entities=(indicator("comtrade:annual:exports", "Total annual merchandise exports"),),
                    ))
                    break
        return results


class BankOfCanadaRates:
    id = "boc-policy-rate"
    name = "Bank of Canada Valet"
    category = "economics"
    interval = timedelta(hours=4)
    overlap = timedelta(days=7)
    window = timedelta(days=60)
    seed_backfill = timedelta(days=120)
    endpoint = "https://www.bankofcanada.ca/valet/observations/V39079/json"

    def fetch(self, client, start, end):
        query = urlencode({"start_date": start.date() - timedelta(days=14), "end_date": end.date()})
        rows = _items(client.request(f"{self.endpoint}?{query}", cache_seconds=900), "observations")
        prior = None
        results = []
        for row in sorted(rows, key=lambda item: item["d"]):
            period = _instant(row["d"])
            raw = row.get("V39079", {}).get("v")
            if raw is None:
                continue
            value = _decimal(raw)
            if prior is not None and prior != value and start.date() <= period.date() <= end.date():
                results.append(report(
                    self, row["d"], f"Bank of Canada overnight rate target moves to {value}%",
                    f"The Bank of Canada target for the overnight rate changed from {prior}% to {value}% on {row['d']}.",
                    f"{self.endpoint}?start_date={row['d']}&end_date={row['d']}", period,
                    {"date": row["d"], "prior": str(prior), "value": str(value)}, precision="observation-date",
                    countries=("CA",), entities=(indicator("V39079", "Canada overnight rate target"),),
                ))
            prior = value
        return results


class EiaWeekTable(HTMLParser):
    def __init__(self, document):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.cells = []
        self.cell = None
        self.feed(document)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells = []
        if tag == "td":
            kind = dict(attrs).get("class")
            if kind in {"B6", "B5", "B3"}:
                self.cell = (kind, [])

    def handle_data(self, data):
        if self.cell:
            self.cell[1].append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell:
            kind, parts = self.cell
            self.cells.append((kind, "".join(parts).strip()))
            self.cell = None
        if tag == "tr" and self.cells and self.cells[0][0] == "B6":
            self.rows.append(self.cells)


class EiaPetroleum:
    id = "eia-petroleum"
    name = "U.S. EIA Weekly Petroleum Supply"
    category = "infrastructure"
    interval = timedelta(hours=4)
    overlap = timedelta(days=16)
    seed_backfill = timedelta(days=42)
    window = timedelta(days=120)
    endpoint = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx"
    series = {
        "WCRFPUS2": "U.S. field production of crude oil",
        "WRPUPUS2": "U.S. petroleum products supplied",
    }

    def fetch(self, client, start, end):
        results = []
        for key, label in self.series.items():
            url = f"{self.endpoint}?n=PET&s={key}&f=W"
            table = EiaWeekTable(client.request_bytes(url, cache_seconds=3600, spacing=0.3).decode("latin-1"))
            if not table.rows:
                raise FetchError("EIA weekly petroleum table is missing")
            for row in table.rows:
                year = int(row[0][1].split("-")[0])
                if not start.year <= year <= end.year:
                    continue
                for pair in zip(row[1::2], row[2::2]):
                    (day_type, day), (value_type, value) = pair
                    if not day or value in {"", "-", "--", "NA", "W"}:
                        continue
                    if (day_type, value_type) != ("B5", "B3"):
                        raise FetchError("Unexpected EIA weekly petroleum columns")
                    month, day = map(int, day.split("/"))
                    period = date(year, month, day)
                    if start.date() <= period <= end.date():
                        amount = int(value.replace(",", ""))
                        results.append(report(
                            self, f"{key}:{period}", f"{label} for the week ending {period}",
                            f"EIA reports {amount:,} thousand barrels per day of {label.lower()} "
                            f"for the week ending {period}." + (
                                " Products supplied is a proxy for demand." if key == "WRPUPUS2" else ""
                            ),
                            url, _instant(str(period)), {"series": key, "date": str(period), "value": amount},
                            precision="observation-date", countries=("US",), entities=(indicator(key, label),),
                        ))
        return results


class UsDroughtMonitor:
    id = "us-drought-monitor"
    name = "U.S. Drought Monitor"
    category = "environment"
    interval = timedelta(hours=4)
    overlap = timedelta(days=14)
    seed_backfill = timedelta(days=28)
    window = timedelta(days=90)
    endpoint = "https://usdmdataservices.unl.edu/api/USStatistics/GetDroughtSeverityStatisticsByAreaPercent"

    def fetch(self, client, start, end):
        query = urlencode({"aoi": "US", "startdate": start.strftime("%m/%d/%Y"),
                           "enddate": end.strftime("%m/%d/%Y"), "statisticsType": 1})
        content = client.request_bytes(f"{self.endpoint}?{query}", cache_seconds=3600).decode("utf-8-sig")
        if content.lstrip().startswith("["):
            rows = json.loads(content)
        else:
            csv_rows = csv.DictReader(content.splitlines())
            if not csv_rows.fieldnames or not {"MapDate", "AreaOfInterest", "D3", "D4"}.issubset(csv_rows.fieldnames):
                raise FetchError("Drought Monitor response is missing its percentage columns")
            rows = list(csv_rows)
        output = []
        for row in rows:
            fields = {str(key).casefold(): value for key, value in row.items() if key is not None}
            if fields.get("areaofinterest") != "CONUS":
                continue
            digits = str(fields["mapdate"])
            period = _instant(f"{digits[:4]}-{digits[4:6]}-{digits[6:]}" if re.fullmatch(r"\d{8}", digits) else digits)
            url = f"{self.endpoint}?{urlencode({'aoi': 'US', 'startdate': period.strftime('%m/%d/%Y'), 'enddate': period.strftime('%m/%d/%Y'), 'statisticsType': 1})}"
            output.append(report(
                self, str(period.date()), f"Contiguous U.S. drought conditions for {period.date()}",
                f"The U.S. Drought Monitor reported {_decimal(str(fields['d3']))}% of the contiguous United States "
                f"in extreme drought or worse, including {_decimal(str(fields['d4']))}% in exceptional drought.",
                url, period, row, precision="observation-date", countries=("US",),
                entities=(("region", "us:conus", "Contiguous United States", "covers", "AreaOfInterest"),),
            ))
        return output


class GlobalTemperature:
    id = "noaa-global-temperature"
    name = "NOAA Climate at a Glance"
    category = "environment"
    interval = timedelta(hours=24)
    overlap = timedelta(days=100)
    seed_backfill = overlap
    window = timedelta(days=180)
    endpoint = "https://www.ncei.noaa.gov/access/monitoring/climate-at-a-glance/global/time-series/globe/land_ocean/1"

    def fetch(self, client, start, end):
        records = []
        for period in _month_ends(start.date(), end.date()):
            url = f"{self.endpoint}/{period.month}/{period.year - 2}-{period.year}.json"
            payload = client.request(url, cache_seconds=21600, spacing=0.3)
            data = payload.get("data")
            if not isinstance(data, dict):
                raise FetchError("NOAA monthly temperature response is missing observations")
            row = data.get(str(period.year))
            if not row or row.get("departure") in (None, "NA"):
                continue
            departure = _decimal(str(row["departure"]))
            label = period.strftime("%B %Y")
            base = payload["description"]["base_period"]
            records.append(report(
                self, str(period), f"Global land and ocean temperature departure in {label}",
                f"NOAA reports a global land and ocean temperature departure of {departure:+} °C in {label} "
                f"relative to the {base} average.",
                url, _instant(str(period)), {"period": str(period), "departure": str(departure), "baseline": base},
                precision="observation-date",
                entities=(indicator("noaa:cag:global:land-ocean", "Global land and ocean temperature departure"),),
            ))
        return records


class TreasuryAuctions:
    id = "treasury-auctions"
    name = "U.S. Treasury Securities Auctions"
    category = "markets"
    interval = timedelta(hours=4)
    overlap = timedelta(days=5)
    seed_backfill = timedelta(days=60)
    window = timedelta(days=14)
    endpoint = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query"

    def fetch(self, client, start, end):
        fields = "cusip,security_type,security_term,auction_date,total_accepted,high_yield,high_discnt_rate,bid_to_cover_ratio"
        query = urlencode({"fields": fields, "filter": f"auction_date:gte:{start.date()},auction_date:lte:{end.date()}",
                           "sort": "auction_date,cusip", "page[size]": 100})
        payload = client.request(f"{self.endpoint}?{query}", cache_seconds=900, spacing=0.5)
        if int(payload.get("meta", {}).get("total-pages", 1)) > 1:
            raise FetchError("Treasury auction window exceeded its page")
        output = []
        for row in _items(payload, "data"):
            if row.get("total_accepted") in (None, "null"):
                continue
            day = row["auction_date"]
            amount = _decimal(row["total_accepted"])
            label = f"{row['security_term']} Treasury {row['security_type'].lower()}"
            reference = f"{self.endpoint}?{urlencode({'filter': f'cusip:eq:{row['cusip']},auction_date:eq:{day}'})}"
            summary = f"Treasury reported ${amount:,.0f} total accepted at its {day} {label} auction."
            output.append(report(self, f"{row['cusip']}:{day}", f"{label} auction on {day}", summary, reference,
                                 _instant(day), row, precision="observation-date", countries=("US",)))
        return output
