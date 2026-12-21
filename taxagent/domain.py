"""Which body of law a document belongs to (GST, Income Tax or Companies Act), and which law a notification relates to.

Sources that know the domain (the CBIC GST portal, the Income Tax portal) set it on the DocumentRef.
For anything else, such as files from the manual inbox, it is detected from the text.
"""
from __future__ import annotations

import re

from .models import LawDomain

_GST = re.compile(r"goods\s+and\s+services\s+tax|\b[CSIU]?GST\b|\bUTGST\b|central\s+tax\s*\(rate\)|"
                  r"integrated\s+tax|union\s+territory\s+tax|compensation\s+cess|input\s+tax\s+credit", re.I)
_IT = re.compile(r"income[\s-]tax|central\s+board\s+of\s+direct\s+taxes|\bCBDT\b|assessment\s+year|"
                 r"direct\s+tax|tax\s+deducted\s+at\s+source|\bTDS\b", re.I)


_CO = re.compile(r"companies\s+act,?\s+2013|registrar\s+of\s+companies|ministry\s+of\s+corporate\s+affairs|"
                 r"limited\s+liability\s+partnership|\bLLP\b|companies\s*\([a-z ,]+\)\s*(amendment\s+)?rules", re.I)


def detect_domain(text: str, title: str = "") -> LawDomain:
    sample = f"{title}\n{text[:20000]}"
    g, i = len(_GST.findall(sample)), len(_IT.findall(sample))
    c = len(_CO.findall(sample))
    if c >= 3 and c >= 2 * max(g, i):
        return LawDomain.COMPANY
    if g == 0 and i == 0:
        return LawDomain.OTHER
    if g >= 2 * i or (g and not i):
        return LawDomain.GST
    if i >= 2 * g or (i and not g):
        return LawDomain.INCOME_TAX
    return LawDomain.GST if g > i else LawDomain.INCOME_TAX


# Which law a notification / circular relates to. Each law is matched by phrases in its title and in the
# update's text or source category. Kept as data so a new Act is one more line.
LAW_KEYS: list[tuple[str, str, re.Pattern]] = [
    # key, domain, pattern matched against a law's title AND an update's category/text
    ("cgst", "gst", re.compile(r"central\s+goods\s+and\s+services\s+tax|\bCGST\b|central\s+tax(?!\s*\(rate\))|"
                               r"circulars?\s+cgst", re.I)),
    ("cgst_rate", "gst", re.compile(r"central\s+tax\s*\(rate\)", re.I)),
    ("igst", "gst", re.compile(r"integrated\s+goods\s+and\s+services\s+tax|\bIGST\b|integrated\s+tax", re.I)),
    ("utgst", "gst", re.compile(r"union\s+territory\s+goods\s+and\s+services\s+tax|\bUTGST\b|union\s+territory\s+tax",
                                re.I)),
    ("cess", "gst", re.compile(r"compensation\s+to\s+states|compensation\s+cess", re.I)),
    # "Income-tax Rules, 2026" and its amendments, e.g. "Income-tax (Eighth Amendment) Rules, 2026"
    ("it2025", "income_tax", re.compile(r"income[\s-]tax\s+act,?\s+2025|income[\s-]tax\b[^.\n]{0,40}?rules,?\s+2026",
                                        re.I)),
    ("it1961", "income_tax", re.compile(r"income[\s-]tax\s+act,?\s+1961|income[\s-]tax\b[^.\n]{0,40}?rules,?\s+1962",
                                        re.I)),
]


LAW_KEY_LABELS = {"cgst": "CGST Act / Rules", "cgst_rate": "CGST rates", "igst": "IGST Act / Rules",
                  "utgst": "UTGST Act / Rules", "cess": "GST Compensation Cess",
                  "it2025": "Income-tax Act, 2025 / Rules, 2026", "it1961": "Income-tax Act, 1961 / Rules, 1962"}


def related_law_keys(doc_type: str, title: str = "", category: str | None = None, text: str = "") -> list[str]:
    """Keys of the law(s) a document is (for Acts / Rules) or relates to (for notifications / circulars).

    The source category and title are decisive; the opening of the text is used only when they say nothing,
    because the body of a notification cites many Acts in passing.
    """
    def keys_in(s: str) -> list[str]:
        return [k for k, _, rx in LAW_KEYS if rx.search(s or "")]

    if doc_type in ("act", "rule", "ordinance"):
        keys = keys_in(title)
        if "cgst" in keys:                  # rate notifications are issued under the CGST Act
            keys.append("cgst_rate")
        return list(dict.fromkeys(keys))
    keys = keys_in(f"{category or ''} {title or ''}")
    if not keys:
        keys = keys_in((text or "")[:4000])[:2]
    return list(dict.fromkeys(keys))
