# 04: Definitions list and editor

**What to build:** Admins create, edit, copy and soft-delete Definitions from a searchable list. Every approved Account can see the list. See spec §8 (screens C0 and C).

**Blocked by:** 02 (Local Admin login)

**Status:** done

**Definitions list (C0)**
- [x] Definitions can be searched by name or SQL, and filtered by connection.
- [x] The columns are: name and description, connection, Outputs, Template and Start Cell, and who updated it and when. Columns that later tickets fill in (last run, Peak Memory, Latest) show "never run" for now.
- [x] The row actions are Run for everyone (wired up in 05), plus Edit, Copy, Ramp test (wired up in 09) and Delete for Admins. The User Role sees only Run. The editor's routes return 403 for the User Role.

**Definition editor (C, Admins only)**
- [x] **Name and description:** the name must be unique among Definitions that aren't deleted.
- [x] **Connection:** a dropdown of the connection names in `ORACLE_CONNECTIONS`. Connection passwords are never shown and never stored in SQLite.
- [x] **SQL and Parameters:** the SQL box, with the Parameters detected from its `:name` placeholders shown read-only.
- [x] **Outputs:** Excel and/or JSON, with at least one chosen.
- [x] **Template:** an upload or replace button. The Template is stored in SQLite with its filename and sha256.
- [x] **Placement:**
  - a Target Sheet dropdown filled from the uploaded Template's sheet names;
  - the Start Cell, which must be a valid A1 reference;
  - the write-headers toggle;
  - rows per sheet (default 1,000,000). This must fit within Excel's 1,048,576-row sheet limit, given the Start Cell's row and the headers.
- [x] An Excel Output requires a Template. A JSON-only Definition doesn't.

**Copy and delete**
- [x] Copy opens the editor pre-filled, with the name "<name> (copy)". Saving returns to the list.
- [x] Delete asks for confirmation, then soft-deletes: the Definition disappears from the list. Its past Jobs and Ramp Tests stay readable and are labelled "definition deleted".
- [x] The Audit Log records Definition creates, edits and deletes.
