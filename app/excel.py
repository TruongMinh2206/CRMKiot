"""Xuất báo cáo ra Excel."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

HEAD_FILL = PatternFill("solid", fgColor="1F6F43")
HEAD_FONT = Font(bold=True, color="FFFFFF")
THIN = Side(style="thin", color="DDDDDD")


def to_xlsx(sheets):
    """sheets: list of (title, columns[(key,label,fmt[,opt])], rows[dict]).
    opt (không bắt buộc): {"wrap": True} xuống dòng trong ô (ô nhiều dòng như ghi chú), {"width": số} độ rộng cột cố định."""
    wb = Workbook()
    wb.remove(wb.active)
    for title, cols, rows in sheets:
        ws = wb.create_sheet(title[:31])
        ws.append([c[1] for c in cols])
        for cell in ws[1]:
            cell.fill = HEAD_FILL
            cell.font = HEAD_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for r in rows:
            ws.append([r.get(c[0]) for c in cols])
        for i, c in enumerate(cols, 1):
            fmt = c[2] if len(c) > 2 else None
            opt = (c[3] if len(c) > 3 else None) or {}
            width = max(10, min(45, max((len(str(r.get(c[0]) or "")) for r in rows), default=8) + 2, len(c[1]) + 2))
            ws.column_dimensions[get_column_letter(i)].width = opt.get("width") or width
            if fmt or opt.get("wrap"):
                for row in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    for cell in row:
                        if fmt:
                            cell.number_format = fmt
                        if opt.get("wrap"):
                            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=len(cols)):
            for cell in row:
                cell.border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def to_report(sheet, title, info, sections):
    """Một trang tính duy nhất: tiêu đề, các dòng thông tin (nhãn, giá trị), rồi các bảng xếp chồng.
    sections: list of (heading, columns[(key,label,fmt)], rows[dict])."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31]
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    for label, value in info:
        ws.append([label, value])
        ws.cell(ws.max_row, 1).font = Font(bold=True)
    widths = {}
    for heading, cols, rows in sections:
        ws.append([])
        ws.append([heading])
        ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        ws.append([c[1] for c in cols])
        top = ws.max_row
        for cell in ws[top]:
            cell.fill = HEAD_FILL
            cell.font = HEAD_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for r in rows:
            ws.append([r.get(c[0]) for c in cols])
        for i, c in enumerate(cols, 1):
            fmt = c[2] if len(c) > 2 else None
            w = max(10, min(45, max((len(str(r.get(c[0]) or "")) for r in rows), default=8) + 2, len(c[1]) + 2))
            widths[i] = max(widths.get(i, 0), w)
            for (cell,) in ws.iter_rows(min_row=top, max_row=ws.max_row, min_col=i, max_col=i):
                cell.border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
                if fmt and cell.row > top:
                    cell.number_format = fmt
    for i, w in widths.items():
        ws.column_dimensions[get_column_letter(i)].width = w
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


MONEY = "#,##0"
PCT = "0.0"
