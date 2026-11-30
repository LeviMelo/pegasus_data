# pegasus_data: status

Generated from the model, the log and the open work (commit cfcf32bc). The paragraph on where the project is and what comes next is written by hand, above this line in STATUS.md.

## Debts: 32 second implementations, the place most decisions rest on first

- `sources/tuss.py` does "read a spreadsheet (xls, xlsx, ods) as a table" beside its home (11 decisions name its component)
- `sources/tuss.py` does "open an archive (zip, RAR, 7z, tar, LHA)" beside its home (11 decisions name its component)
- `sources/sigtap.py` does "open an archive (zip, RAR, 7z, tar, LHA)" beside its home (11 decisions name its component)
- `sources/ibge_tracts.py` does "read a spreadsheet (xls, xlsx, ods) as a table" beside its home (11 decisions name its component)
- `sources/ibge_tracts.py` does "open an archive (zip, RAR, 7z, tar, LHA)" beside its home (11 decisions name its component)
- `sources/ibge_links.py` does "read a spreadsheet (xls, xlsx, ods) as a table" beside its home (11 decisions name its component)
- `sources/ibge_cnefe.py` does "open an archive (zip, RAR, 7z, tar, LHA)" beside its home (11 decisions name its component)
- `sources/ibge_arranjos.py` does "open an archive (zip, RAR, 7z, tar, LHA)" beside its home (11 decisions name its component)
- `sources/census_commuting.py` does "read a spreadsheet (xls, xlsx, ods) as a table" beside its home (11 decisions name its component)
- `sources/census_commuting.py` does "open an archive (zip, RAR, 7z, tar, LHA)" beside its home (11 decisions name its component)
- `sources/census_codes.py` does "open an archive (zip, RAR, 7z, tar, LHA)" beside its home (11 decisions name its component)
- `sources/anac_air.py` does "read a spreadsheet (xls, xlsx, ods) as a table" beside its home (11 decisions name its component)

## Stated and checked by nothing

- 23 capabilities
- 7 invariants
- 74 concepts

## Other projects reach 22 names that are not exported

- `geography`: pegasus_project, nees-gt-ms, abnc2027_neuro
- `modelled`: pegasus_project, abnc2027_neuro
- `linkage`: pegasus_project, abnc2027_neuro
- `semantics`: pegasus_project, nees-gt-ms
- `locate`: pegasus_project
- `_request`: pegasus_project
- `extract`: pegasus_project, abnc2027_neuro
- `fields`: pegasus_project, abnc2027_neuro
- `_query_engine`: pegasus_project
- `decode`: pegasus_project
- `sources`: pegasus_project
- `resources`: pegasus_project
- `retrieve`: pegasus_project
- `conditions`: nees-gt-ms
- `normalize`: nees-gt-ms
- `snapshot`: nees-gt-ms
- `rates`: abnc2027_neuro
- `api`: abnc2027_neuro
- `proximity`: abnc2027_neuro
- `sidra`: abnc2027_neuro
- `config`: abnc2027_neuro
- `procedure_window as pd_window`: abnc2027_neuro

## Open questions: 45

- OQ-3 ** (2026-10-04, re-measured over every column present in data: 175 coded columns reached no table; 84 still do
- OQ-8 ** (2026-10-04: 185 columns in data had no official name; 156 still do, chiefly SIA UO (74), legacy APAC, SIH 
- OQ-17 **`V.pii_disclosure`.** Real professional and director CPFs, and re-identifiable patient records carrying HIV 
- OQ-18 **Does `CNS_PAC` in PAINEL_ONCOLOGIA and CMD behave like SIASUS's obfuscated CNS?** It appears in 11,628 files
- OQ-22 **Exhaustiveness is true of one crawl.** "207,030 data files, 100% bound to a declared dataset" means nothing 
- OQ-54 ** (2026-10-04: all eight large APAC `.duck.zip` exports are now described, 5.8 + 6.6 GB fetched whole from th
- OQ-56 **Did public SINAN files carry `DT_NASC` before the post-LGPD rewrite?** (2026-10-04: microdatasus's SINAN sam
- OQ-60 ** (BASE_AIH1 answered 2026-10-04 from a 100,000-row sample read over HTTP: `CO_IDADE_SIH` is the packed unit+
- OQ-61 **Values no source names and no other column settles.** (SIH-SP `SERV_CLA` 000000 measured 2026-09-30 against 
- OQ-64 ** (2026-10-04 audit by exact field name over every local document: 10 confirmed, 1 contradicted (SIM NUMERODO

## Plans: 13

- agent-interface
- cubes
- editions
- legacy-audit-2026-11-21
- linkage-evidence
- linkage-theory
- linkage
- population
- principles-audit-2
- race
- raw-downloads
- recon
- storage

## The log

- 256 decisions, 246 in force; 41 of 79 components have no decision naming them
- 265 measurements; 173 do not say which commit they measured
