# 06: Template fidelity

**What to build:** Excel Outputs look like their Template:
- every data row carries the Style Row's formatting;
- when headers are on, they go in the row above the Start Cell;
- long exports continue on Split Sheets;
- values Excel can't hold are cleaned and counted.

See spec §7.1, step 6.

**Blocked by:** 05 (First Export end-to-end)

**Status:** ready-for-agent

**Style Row**
- [ ] Data column *i* takes the style of the Template cell at (Start Cell row, Start Cell column + *i*). That style goes on every data row, including cells whose value is null.
- [ ] Styles are copied by sharing the Template cell's style reference, not by copying each attribute.

**Headers and placement**
- [ ] With headers on, the column names go in the row above the Start Cell, and data still starts at the Start Cell.
- [ ] Template content below the Start Cell's row is overwritten. Rows are not inserted.

**Split Sheets**
- [ ] After `rows_per_sheet` data rows (default 1,000,000), a new sheet is copied from the original, untouched Target Sheet, and the data continues at the same Start Cell.
- [ ] The sheets are named `<Target>`, `<Target> (2)`, `<Target> (3)` and so on.
- [ ] Split Sheets keep the Template's styles, values and merged cells. Images and charts are not copied, and this limit is documented.

**Data cleaning**
- [ ] Timezone-aware datetimes become UTC without a timezone.
- [ ] Illegal XML control characters are removed.
- [ ] Text longer than 32,767 characters is cut to that length.
- [ ] The number cleaned of each kind is recorded on the Job (`cleaning_counts`) and shown on the job page.
- [ ] The JSON Output keeps the original values.

**Tests**
- [ ] Using a small `rows_per_sheet` such as 3, the tests prove: the split, the sheet naming, the style on every row of every sheet, and the styling of null cells.
