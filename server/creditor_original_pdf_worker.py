"""Bounded, one-shot parser: validate opaque original PDF, never execute/render."""
import re
import sys

MAX_FILE=4*1024*1024
ACTIVE=re.compile(r"/(?:A|AA|JS|JavaScript|Launch|OpenAction|RichMedia|EmbeddedFiles|EmbeddedFile|Filespec|XFA|AcroForm|SubmitForm|GoToR|URI|Movie|Sound|Rendition|ImportData|RemoteGoTo)\b")


def validate(content):
    if not 10<=len(content)<=MAX_FILE or not re.match(rb"%PDF-[12]\.[0-9]\r?\n",content) or not content.rstrip().endswith(b"%%EOF"):raise ValueError("Invalid PDF signature")
    import pymupdf as fitz
    with fitz.open(stream=content,filetype="pdf") as doc:
        if doc.is_encrypted or doc.needs_pass or doc.is_repaired or not 1<=doc.page_count<=100 or doc.embfile_count() or not 1<=doc.xref_length()<=10000:raise ValueError("Unsupported original PDF")
        for page in doc:
            if page.get_links() or page.first_annot is not None or page.first_widget is not None:raise ValueError("Active original PDF content")
        for n in range(1,doc.xref_length()):
            text=doc.xref_object(n,compressed=True)
            # PDF names may use #xx escapes. Normalize before checking name
            # tokens; reject any active actions rather than altering originals.
            text=re.sub(r"#([0-9A-Fa-f]{2})",lambda m:chr(int(m.group(1),16)),text)
            if ACTIVE.search(text):raise ValueError("Active original PDF object")


def main():
    if sys.platform!="win32":
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(5,5))
        resource.setrlimit(resource.RLIMIT_AS,(384*1024*1024,384*1024*1024))
    try:validate(sys.stdin.buffer.read(MAX_FILE+1))
    except Exception:return 2
    sys.stdout.buffer.write(b"OK")
    return 0


if __name__=="__main__":sys.exit(main())
