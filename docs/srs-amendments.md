# Proposed SRS changes for version 1.1

These changes bring the course's programming requirements (web scraping and the use of an API) into the SRS without weakening its privacy rules. They were agreed in principle on 9 Dec 2026 and should be copied into the Word SRS, with a new row in Table 38, before Phase 6 starts.

## Changed requirements

**NFR-SEC-001 (changed).** The system shall send no collected data off the PC. During scans its only network traffic shall be ICMP echo to the default gateway and DNS queries to the configured DNS servers. Outside scans, the only other traffic shall be the HTTPS request made by the `update-kb` command (FR-KB-001), which contains no data about the PC.

**Section 5.4 (changed).** Add two rows to Table 27:

| Protocol | Destination | Purpose | Limit |
|---|---|---|---|
| HTTPS (TCP 443) | learn.microsoft.com | Refresh device error-code explanations (FR-KB-001), only when the user runs `update-kb` | 1 page per run, 15 s timeout |
| HTTP on loopback | 127.0.0.1 only | Local read-only API (FR-API-001), only while the user runs `serve` | Listens on loopback only |

Replace "The system opens no listening ports" with: "The system opens no listening port except the loopback-only port of the `serve` command, and only while that command runs."

**Table 6 and DE-01 (changed).** Replace "psutil, wmi (with pywin32)" with "psutil, pywin32 (WMI is used through pywin32's COM support)". See decision D27 in the implementation plan.

**Figure 3 and VR-02 (changed).** Add the state "Cancelled", reached from "Confirmed" when the restore point (BR-03) or the snapshot (BR-02) cannot be created. Nothing has changed at that point, so neither "Declined" nor "Rolled back" describes it correctly. See decision D29.

## New requirements

| ID | Requirement | Priority | Verification |
|---|---|---|---|
| FR-KB-001 | The system shall provide an `update-kb` command that downloads Microsoft's Device Manager error-code page and stores each code with its meaning in a local JSON cache. | Low | T |
| FR-KB-002 | Scans shall read error-code meanings from the local cache, falling back to a copy bundled with the program, and shall never contact the internet. | Medium | T, I |
| FR-KB-003 | When the download or parsing fails, the system shall keep the existing cache unchanged and report the reason. | Medium | T |
| FR-API-001 | The system shall provide a `serve` command that offers the latest scan, its findings, the history and the report as JSON over HTTP on the loopback interface only. | Low | T |
| FR-API-002 | The local API shall offer read-only GET endpoints and shall have no way to apply, undo or purge anything. | High | T, I |
| NFR-POR-004 | The system shall be distributed as a single Windows executable that runs on the platforms in NFR-POR-001 without a separate Python installation. | Medium | D |

## Traceability

FR-KB-001 to 003 trace to SN-01 (explain problems) and SN-06 (privacy). FR-API-001 and 002 trace to SN-07 (easy to extend and evaluate) and SN-06. NFR-POR-004 traces to SN-07.
