const encoder = new TextEncoder();
const encode = text => encoder.encode(text);
const jsonCell = value => value == null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
const safeCell = value => /^[\s\uFEFF]*[=+@\-＝＋＠－]|^[\t\r\n]/u.test(value) ? "'" + value : value;
const crcTable = Array.from({ length: 256 }, (_, index) => {
  let crc = index;
  for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  return crc >>> 0;
});

function crc32(bytes) {
  let crc = 0xffffffff;
  for (const byte of bytes) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 255];
  return (crc ^ 0xffffffff) >>> 0;
}

function storedZip(files) {
  const chunks = [], directory = [];
  let offset = 0, size = 0;
  for (const [path, contents] of Object.entries(files)) {
    const file = encode(contents), name = encode(path), crc = crc32(file);
    const local = new Uint8Array(30);
    const l = new DataView(local.buffer);
    l.setUint32(0, 0x04034b50, true);
    l.setUint16(4, 20, true);
    l.setUint16(12, 33, true);
    l.setUint32(14, crc, true);
    l.setUint32(18, file.length, true);
    l.setUint32(22, file.length, true);
    l.setUint16(26, name.length, true);
    const central = new Uint8Array(46);
    const c = new DataView(central.buffer);
    c.setUint32(0, 0x02014b50, true);
    c.setUint16(4, 20, true);
    central.set(local.subarray(4, 28), 6);
    c.setUint32(42, offset, true);
    chunks.push(local, name, file);
    directory.push(central, name);
    offset += local.length + name.length + file.length;
    size += central.length + name.length;
  }
  const end = new Uint8Array(22);
  const e = new DataView(end.buffer);
  e.setUint32(0, 0x06054b50, true);
  e.setUint16(8, directory.length / 2, true);
  e.setUint16(10, directory.length / 2, true);
  e.setUint32(12, size, true);
  e.setUint32(16, offset, true);
  return [...chunks, ...directory, end];
}

function xmlText(value) {
  return value.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/gu, "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

function excel(rows, columns) {
  const spreadsheet = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
  const office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
  const packageNS = "http://schemas.openxmlformats.org/package/2006";
  const rowXML = [columns, ...rows.map(row => columns.map(key => row[key]))].map((row, i) => {
    const cells = row.map(value => typeof value === "number" ? `<c><v>${value}</v></c>` :
      `<c t="inlineStr"><is><t xml:space="preserve">${xmlText(jsonCell(value))}</t></is></c>`).join("");
    return `<row r="${i + 1}">${cells}</row>`;
  }).join("");
  const files = {
    "[Content_Types].xml": `<Types xmlns="${packageNS}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>`,
    "_rels/.rels": `<Relationships xmlns="${packageNS}/relationships"><Relationship Id="rId1" Type="${office}/officeDocument" Target="xl/workbook.xml"/></Relationships>`,
    "xl/workbook.xml": `<workbook xmlns="${spreadsheet}" xmlns:r="${office}"><sheets><sheet name="筛选结果" sheetId="1" r:id="rId1"/></sheets></workbook>`,
    "xl/_rels/workbook.xml.rels": `<Relationships xmlns="${packageNS}/relationships"><Relationship Id="rId1" Type="${office}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>`,
    "xl/worksheets/sheet1.xml": `<worksheet xmlns="${spreadsheet}"><sheetData>${rowXML}</sheetData></worksheet>`,
  };
  return new Blob(storedZip(files), { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
}

export function download(rows, columns, type) {
  const csvRow = row => row.map(value => '"' + safeCell(jsonCell(value)).replaceAll('"', '""') + '"').join(",");
  const data = {
    json: () => new Blob([JSON.stringify(rows, null, 2)], { type: "application/json" }),
    csv: () => new Blob(["\uFEFF", [csvRow(columns), ...rows.map(row => csvRow(columns.map(key => row[key])))].join("\r\n")], { type: "text/csv;charset=utf-8" }),
    xlsx: () => excel(rows, columns),
  }[type]();
  const url = URL.createObjectURL(data);
  const link = Object.assign(document.createElement("a"), { href: url, download: `observatory-filtered.${type}` });
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
}
