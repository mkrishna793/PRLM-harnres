"""Create a small fictional cooling project in an empty, dedicated input directory."""
from pathlib import Path
import sys
import pymupdf
from openpyxl import Workbook

root = Path(sys.argv[1] if len(sys.argv)>1 else ".smater/cooling-input")
root.mkdir(parents=True,exist_ok=False)
(root/"register.txt").write_text(
    "DC-4 backup mode. Use duty.xlsx and catalogue.csv. Purchase one eligible unit. "
    "Minimize purchase cost. Use useful cooling kW / COP for input power. "
    "Rev A limit of 8.0 kW is superseded. Use note 6 on issued E-42 Rev B (scan.pdf).\n")
(root/"catalogue.csv").write_text(
    "unit,capacity_kW,COP,cost_USD\nA,23,3.2,9000\nB,22,4.0,8100\n"
    "C,25,3.6,9300\nD,24,4.2,10500\n")
book = Workbook()
sheet = book.active
sheet.title = "Backup"
sheet.append(["Mass flow kg/s","Specific heat kJ/(kg K)","Temperature rise K"])
sheet.append([0.70,4.0,8])
book.save(root/"duty.xlsx")
with pymupdf.open() as paper, pymupdf.open() as scan:
    page = paper.new_page(width=430,height=180)
    page.draw_rect((12,12,418,168))
    page.insert_text((28,44),"E-42    /    REV B    /    ISSUED",fontsize=15)
    page.insert_text((28,84),"NOTE 6    DC-4    BACKUP DUTY",fontsize=12)
    page.insert_text((28,112),"Maximum electrical input per unit: 6.5 kW",fontsize=15)
    page.insert_text((28,145),"This note replaces Rev A.",fontsize=11)
    target=scan.new_page(width=430,height=180)
    target.insert_image(target.rect,stream=page.get_pixmap(matrix=pymupdf.Matrix(2,2)).tobytes("png"))
    scan.save(root/"scan.pdf")
print(root)
