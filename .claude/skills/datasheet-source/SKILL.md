---
name: datasheet-source
description: Retrieve a datasheet or vendor pin table and extract usable text from it. Use before any task needing pin numbers, supply rails, package details or timing — and before concluding a document cannot be obtained.
---

# Getting a datasheet

Retrieval knowledge, learned the hard way on this project so it does not have
to be rediscovered.

## Order of attempts

**1. The workspace.** `ls references/` — and any subdirectories. Documents get
dropped there. This was skipped once, leading to a wasted scraping effort and
an incorrect claim that nothing had been supplied.

**2. `vendor/`** — already-transcribed tables live in `vendor/pinouts/*.csv`
and `vendor/SoC_PolarFire.lib`.

**3. The manufacturer**, with the host quirks below.

## What works, by host

| Host | Behaviour |
|---|---|
| **TI** `ti.com/lit/ds/symlink/<part>.pdf` | Reliable. Serves PDFs to plain `curl`. |
| **Microchip** `microchip.com`, `ww1.microchip.com/downloads/aemDocuments/...` | **403 to all automated requests**, product pages included. |
| **Microchip** `ww1.microchip.com/downloads/en/DeviceDoc/<DOC>.pdf` | Sometimes works where `aemDocuments` does not — the VSC8552 came through this way. Worth one attempt. |
| **Analog Devices** `analog.com` | Times out on `curl`; `WebFetch` sometimes saves the PDF locally even while reporting failure — check the path in the error. |
| **Farnell** `farnell.com/datasheets/<id>.pdf` | Reliable mirror. Got the LTC2387-18 after ADI failed. |
| **RS** `docs.rs-online.com/...` | Reliable mirror. |
| **Mouser** `mouser.com/datasheet/...` | Usually returns a 13,897-byte HTML error page. Check `file -b` before trusting a 200. Confirmed again on the ADP5074: HTTP 200, 13 897 bytes, `HTML document`. |
| **SnapEDA / SnapMagic**, **ComponentSearchEngine**, **Ultra Librarian** | 403 or an account wall. **ECAD models are not automatable** — ask the human, or build the footprint from the package drawing. |

**Delete a failed download immediately.** A Mouser HTML error page was left on
disk as `references/ADP5074.pdf` for an hour. Anything reading the directory
listing — a person, a later session, `ls references/` as step 1 of this very
skill — would conclude the datasheet had been obtained. A wrong file is worse
than a missing one.

Always verify what you actually got:

```bash
curl -sL --max-time 45 -A "Mozilla/5.0 ... Chrome/120" -o out.pdf "$URL" \
  -w "%{http_code} %{size_download}\n"
file -b out.pdf     # must say "PDF document"
```

## Extracting

```bash
pip install pypdf
python -c "
from pypdf import PdfReader
r = PdfReader('out.pdf')
with open('out.txt','w',encoding='utf-8') as f:
    for i,p in enumerate(r.pages):
        f.write('\n===== PAGE %d =====\n' % (i+1) + (p.extract_text() or ''))
print(len(r.pages),'pages')"
```

Then find the pin table:

```bash
grep -n -i -A40 "PIN FUNCTIONS\|Pin Function Descriptions\|PIN DESCRIPTION\|Pin Function Table" out.txt
```

Some documents embed the pin list as a spreadsheet attachment. Worth checking,
though the VSC8552 copy here did not have one:

```bash
python -c "
from pypdf import PdfReader
r=PdfReader('out.pdf'); print(list(getattr(r,'attachments',{}) or {}))"
```

## Rules

**Never take pin numbers from a search-result summary.** Two searches gave two
different, both wrong, pinouts for the LTC2387-18. Search is for *finding the
document*; the document is for reading the numbers.

**Image-only PDFs extract to nothing.** The Koheron datasheet is scanned images
— text extraction returns fonts and JPEG streams. Use the HTML user guide
instead, or another source.

**A big BGA may not be extractable at all.** The VSC8552's 256 balls live in
pin-diagram figures; only 27 came out cleanly. When that happens, say so rather
than reconstructing a grid from mangled figure text — and consider whether the
part is right for the job, which in that case it was not.

**A vendor rule file beats your own transcription of it.** The same applies to
fabricator capability documents, not just datasheets: PCBWay's real
`.kicad_dru` sat in `references/` while three of its numbers were re-typed into
`write_project` and each drifted. Running the vendor's file against the board
found 199 inner-layer traces 10 µm under minimum — a per-layer rule the
project's own settings structurally could not express (D-025). Fetch the file,
keep it in `references/`, and point the tool at it unchanged.

**Record where it came from.** Add the document to `REFERENCES.md` and set
`pin_source` on the part. See the `part-intake` skill.
