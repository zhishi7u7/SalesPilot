"""PPT 版面体检：检查形状越界 + 文本框容量是否够。"""
import glob
import re
import xml.etree.ElementTree as ET

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}
EMU = 914400.0
PAGE_W, PAGE_H = 13.333, 7.5


def char_w(ch, fs):
    if "\u4e00" <= ch <= "\u9fff" or ch in "，。、；：？！「」（）·—→…":
        return fs * 1.0
    if ch == " ":
        return fs * 0.28
    return fs * 0.52


def run_width(text, fs):
    return sum(char_w(c, fs) for c in text) / 72.0  # inch


def wrap_lines(text, fs, box_w):
    """按框宽估算换行数。"""
    avail = max(box_w - 0.22, 0.2)
    lines, cur = 1, 0.0
    for ch in text:
        w = char_w(ch, fs) / 72.0
        if cur + w > avail:
            lines += 1
            cur = w
        else:
            cur += w
    return lines


def check(path):
    tree = ET.parse(path)
    root = tree.getroot()
    issues = []
    for sp in root.iter():
        tag = sp.tag.split("}")[-1]
        if tag != "sp":
            continue
        off = sp.find(".//a:off", NS)
        ext = sp.find(".//a:ext", NS)
        if off is None or ext is None:
            continue
        x = int(off.get("x")) / EMU
        y = int(off.get("y")) / EMU
        w = int(ext.get("cx")) / EMU
        h = int(ext.get("cy")) / EMU
        if x + w > PAGE_W + 0.02 or y + h > PAGE_H + 0.02 or x < -0.01 or y < -0.01:
            issues.append("  OUT-OF-PAGE  x=%.2f y=%.2f w=%.2f h=%.2f (right=%.2f bottom=%.2f)" % (x, y, w, h, x + w, y + h))

        tx = sp.find(".//p:txBody", NS)
        if tx is None:
            continue
        total_h = 0.0
        for para in tx.findall("a:p", NS):
            runs = para.findall("a:r", NS)
            if not runs:
                continue
            fs = 12.0
            for r in runs:
                rpr = r.find("a:rPr", NS)
                if rpr is not None and rpr.get("sz"):
                    fs = max(fs if fs != 12.0 else 0, int(rpr.get("sz")) / 100.0)
            text = "".join((r.find("a:t", NS).text or "") for r in runs if r.find("a:t", NS) is not None)
            if text.strip() == "" and len(text) == 0:
                total_h += fs * 1.2 / 72.0
                continue
            lnspc = para.find(".//a:lnSpc/a:spcPct", NS)
            mult = int(lnspc.get("val")) / 100000.0 if lnspc is not None else 1.0
            n = wrap_lines(text, fs, w)
            total_h += n * fs * 1.22 * mult / 72.0
            spcaft = para.find(".//a:spcAft/a:spcPts", NS)
            if spcaft is not None:
                total_h += int(spcaft.get("val")) / 100.0 / 72.0
        if total_h > h + 0.06:
            snippet = "".join((t.text or "") for t in tx.findall(".//a:t", NS))[:34]
            issues.append("  TEXT-OVERFLOW x=%.2f y=%.2f w=%.2f h=%.2f  need≈%.2f  | %s" % (x, y, w, h, total_h, snippet))
    return issues


files = sorted(glob.glob("/tmp/pptcheck/ppt/slides/slide*.xml"),
               key=lambda p: int(re.search(r"slide(\d+)", p).group(1)))
total = 0
for f in files:
    iss = check(f)
    if iss:
        print("\n[%s]" % f.split("/")[-1])
        for i in iss:
            print(i)
        total += len(iss)
print("\n==== 共 %d 处待确认问题（%d 页）====" % (total, len(files)))
