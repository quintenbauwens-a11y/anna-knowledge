"""
Manually written knowledge for Anna that is not in Contentful (e.g. Upload & preview / Upload & See).

Every CSV in knowledge/ (columns: title, source, content) becomes
  guides/<csv name>/<article-slug>/index.html  +  guides/<csv name>/sitemap.xml
so Engaige can sync it like the other sitemaps. Edit the CSV on GitHub; it takes effect on the next build.
"""
import csv, glob, html, os, re, unicodedata
import markdown
from xml.sax.saxutils import escape as xml_escape


def slugify(text):
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t[:80].strip("-") or "article"


def build_guides(root, out_dir, site_url, today):
    """Returns a list of (name, pages, sitemap url) and a list of problems for the report."""
    rows_out, problems = [], []
    for path in sorted(glob.glob(os.path.join(root, "knowledge", "*.csv"))):
        name = slugify(os.path.splitext(os.path.basename(path))[0])
        try:
            with open(path, encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
        except Exception as ex:  # a broken CSV must never stop the build
            problems.append((name, f"could not read the CSV: {type(ex).__name__}: {ex}"))
            continue
        base_dir = os.path.join(out_dir, "guides", name)
        os.makedirs(base_dir, exist_ok=True)
        built, seen = [], set()
        for i, r in enumerate(rows, start=2):
            title, content = (r.get("title") or "").strip(), (r.get("content") or "").strip()
            if not title or not content:
                problems.append((name, f"row {i}: empty title or content, skipped"))
                continue
            slug = slugify(title)
            n = 2
            while slug in seen:
                slug = f"{slugify(title)}-{n}"; n += 1
            seen.add(slug)
            # a list or table right after a text line needs a blank line before it in Markdown
            content = re.sub(r"(?m)^(?!\s*(?:(?:[-*]|\d+\.)\s|\|))(.+)\n(?=\s*(?:(?:[-*]|\d+\.)\s|\|))", r"\1\n\n", content)
            body = markdown.markdown(content, extensions=["sane_lists", "tables"])
            body = re.sub(r"<(/?)h([1-5])>", lambda m: f"<{m.group(1)}h{int(m.group(2)) + 1}>", body)
            source = (r.get("source") or "").strip()
            page = ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                    f"<title>{html.escape(title)}</title></head><body>"
                    f"<h1>{html.escape(title)}</h1>"
                    + (f"<p><strong>Source:</strong> {html.escape(source)}</p>" if source else "")
                    + body
                    + f"<hr><p><small>Generated from knowledge/{html.escape(os.path.basename(path))} for Anna's knowledge base.</small></p>"
                    "</body></html>")
            d = os.path.join(base_dir, slug)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
                fh.write(page)
            built.append(slug)
        base = f"{site_url}/guides/{name}"
        with open(os.path.join(base_dir, "sitemap.xml"), "w", encoding="utf-8") as fh:
            fh.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n')
            for slug in built:
                fh.write(f"  <url><loc>{xml_escape(base + '/' + slug + '/')}</loc><lastmod>{today}</lastmod></url>\n")
            fh.write("</urlset>\n")
        rows_out.append((name, len(built), base + "/sitemap.xml"))
    return rows_out, problems
