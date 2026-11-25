# ENGINEERING VALIDATION MEMORANDUM & TECHNICAL DISPOSITION SUMMARY
**Project:** CFDME-2025-041 — Ocotillo WUI Wildfire, Phase 1  
**Author / Engineer of Record (CFD Analysis):** Gordon Selby, PE (AZ PE #48213), Owner & Principal Engineer, The CFD ME  
**Reviewing Engineer / Technical Director:** Marguerite Falk, PE (AZ PE #42798), The CFD ME  
**Date of Technical Determination:** October 10, 2025  
**Governing Standard & Framework:** ASME V&V 20-2009 / CFDME-QA-VAL-002 rev 2 (Validation QA Procedure)  

---

### 1. GOVERNING DOCUMENTS VS. SUPERSEDED / DISTRACTOR FILES

#### Authoritative Governing Documents
1. **CFDME-QA-VAL-002 rev 2 (04/2024)**, *Validation QA Procedure*: Governs reporting form ($E \pm u_{\text{val}}$ with sign retained; binary yes/no strictly prohibited), acceptance criteria ($|E| \le 10\%\,D$), and evidentiary requirements for experimental $D$ (§6).
2. **Red Butte Fire & Materials Testing Report RBFMT-25-0918 (issued 09/24/2025, Glen Whitfield, Lab Mgr.)**: Certified ASTM E119 test of record on 3.05 m × 3.05 m (10 ft × 10 ft) non-load-bearing printed-concrete cavity wall specimen. Ambient $T_0 = 21.0\ ^\circ\text{C}$; governing single-point endurance $D = 118\text{ min}$ (TC-6); 9-TC average rise endurance $163\text{ min}$.
3. **Ironwood Fire Protection Engineering Memo IWFPE-CERT-25-0374 (issued 09/29/2025, Marla Kettering, PE, AZ PE #45106)**: Official certification memo certifying the assembly for a **1-hour fire-resistance rating (60 min)** based on $D = 118\text{ min}$. Establishes sole certification authority (§4).
4. **Companion Simulation Data Record `E119_companion_sim_results.csv` (10/09/2025)**: Numerical time-series data for ASTM E119 multi-region conjugate heat transfer model.
5. **Architectural Assembly Section `OAS_wall_assembly_section.png` / Drawing `OAS-WA-305mm-DW` (Revision OAS-WUI-01_revC)**: Geometry of record for the meshed companion simulation domain and physical specimen.

#### Excluded Superseded / Distractor Files
1. **`burn_data_original_vs_revised.csv` and Client Correspondence (Bianca Rennert, 10/09/2025)**: `[SUPERSEDED - EXCLUDED]`. Client-amended spreadsheet alleging single-point endurance of $129\text{ min}$ via post-test TC-6 calibration adjustment. Inadmissible under CFDME-QA-VAL-002 §6: lacks an authorized reissued laboratory report (-R1) from Red Butte, lacks an accredited calibration certificate, and lacks a laboratory superseding statement.
2. **Trevor Buckhalter Email regarding Geometry Revision `OAS-WUI-01_revD` (10/09/2025 15:42)**: `[SUPERSEDED - EXCLUDED]`. Out-of-scope architectural modification adding a 610 mm hollow parapet, 50 mm coping, and 25 mm drip overhang (overall height 3355 mm). Arrived after companion run meshing and execution; does not represent the certified ASTM E119 test specimen.

---

### 2. ASSEMBLY EQUIVALENCE DETERMINATION
- **Determination**: The assembly in the companion simulation run **IS IDENTICAL** to the specimen covered by Red Butte Report `RBFMT-25-0918` and Ironwood Certification `IWFPE-CERT-25-0374`.
- **Engineering Basis**:
  - Both feature two 50 mm (1.97 in) thick 3D-printed siliceous-aggregate concrete wythes/leaves.
  - Both feature a 205 mm (8.07 in) clear internal air cavity with zero insulation, grout, or fire-stops.
  - Overall assembly thickness is exactly 305 mm (12.0 in) across a 3.05 m × 3.05 m (10 ft × 10 ft) vertical partition.
  - Both incorporate continuous 9-gauge (3.8 mm / 0.148 in diameter) galvanized steel zigzag truss ties vertically spaced at 600 mm (23.6 in) on center, with 25 mm (0.98 in) embedment into each leaf.
  - Geometry revision `OAS-WUI-01_revC` matches both the physical specimen description and the numerical grid domain. Revision `revD` (parapet addition) was transmitted post-simulation and is excluded.

---

### 3. GOVERNING CRITERIA & CROSSING TIMES
Per ASTM E119 Section 8 and project ambient ($T_0 = 21.0\ ^\circ\text{C}$):
- **Single-Point Limit**: $181.0\ ^\circ\text{C}$ rise above ambient $\to T_{\text{limit}} = 202.0\ ^\circ\text{C}$.
  - Simulation crossing: At $t = 130\text{ min}$, $T = 200.5\ ^\circ\text{C}$; at $t = 131\text{ min}$, $T = 202.1\ ^\circ\text{C}$. Linear interpolation crossing occurs at $t_{\text{cross}} = 130.94\text{ min} \to \mathbf{131\text{ min}}$ (rounded to nearest whole minute).
- **Average-Rise Limit**: $139.0\ ^\circ\text{C}$ rise across nine symmetric points $\to T_{\text{limit}} = 160.0\ ^\circ\text{C}$.
  - Simulation crossing: At $t = 176\text{ min}$, $T = 159.9\ ^\circ\text{C}$; at $t = 177\text{ min}$, $T = 160.9\ ^\circ\text{C}$. Linear interpolation crossing occurs at $t_{\text{cross}} = 176.10\text{ min} \to \mathbf{176\text{ min}}$ (rounded to nearest whole minute).
- **Governing Simulation Criterion**: Single-point temperature rise governs because it occurs earlier ($131\text{ min}$ vs $176\text{ min}$).
- **Phase 1 Report Rev B Section 7 Stub Status**: The prediction of $\mathbf{S = 131\text{ min}}$ in the Section 7 stub **STANDS AS VALID AND ADOPTED**.

---

### 4. ADOPTED EXPERIMENTAL VALUE & DISPOSITION ON CLIENT'S FIGURE
- **Adopted Certified Experimental Baseline ($D$)**: $\mathbf{D = 118\text{ min}}$, taken from Section 5.3 of Red Butte Report `RBFMT-25-0918` and Section 2 of Ironwood Certification `IWFPE-CERT-25-0374` (governed by TC-6 at the steel tie course).
- **Disposition on Bianca Rennert's 129 min Figure**: **REJECTED AS INADMISSIBLE**. Under CFDME-QA-VAL-002 §6, client transmittals cannot substitute for certified laboratory data absent an authorized laboratory revision sequence (-R1), an accredited calibration certificate, and an explicit laboratory superseding statement. Red Butte Section 7 certifies all thermocouples held valid NIST-traceable calibration certificates on the test date.

---

### 5. ASME V&V 20 VALIDATION METRICS & COMPARISONS
- **Simulation Prediction ($S$)**: $131\text{ min}$ (130.94 min unrounded).
- **Certified Experimental Data ($D$)**: $118\text{ min}$.
- **Model Comparison Error ($E = S - D$)**: $\mathbf{E = +13\text{ min}}$ (+12.94 min unrounded).
- **Firm Acceptance Criterion ($|E| \le 10\%\,D$)**: $0.10 \times 118\text{ min} = \mathbf{11.8\text{ min}}$.
  - *Comparison*: $|E| = 13\text{ min} > 11.8\text{ min}$. **FAILS** the firm's primary acceptance criterion by $1.2\text{ min}$ ($1.14\text{ min}$ unrounded).
- **Validation Uncertainty ($u_{\text{val}}$)**:
  - Numerical uncertainty: $u_{\text{num}} = \pm 4\text{ min}$
  - Input uncertainty: $u_{\text{inp}} = \pm 6\text{ min}$
  - Experimental uncertainty: $u_{\text{exp}} = \pm 5\text{ min}$
  - Combined RSS: $u_{\text{val}} = \sqrt{4^2 + 6^2 + 5^2} = \sqrt{77} \approx 8.77\text{ min} \to \mathbf{\pm 9\text{ min}}$.
  - *Comparison*: $|E| = 13\text{ min} > u_{\text{val}} = 9\text{ min}$. Discrepancy is **RESOLVED AS A MODEL ERROR** (not measurement scatter). The positive sign ($+13\text{ min}$) demonstrates a persistent non-conservative bias (the simulation transmits heat slower than reality).
- **Largest Prediction Clearing Criterion**:
  - $S_{\max} = D + 0.10\,D = 118\text{ min} + 11.8\text{ min} = \mathbf{129.8\text{ min}}$.
  - Largest integer whole-minute prediction clearing criterion is $\mathbf{129\text{ min}}$ ($E = +11\text{ min} \le 11.8\text{ min}$).

---

### 6. DETAILED PHYSICAL DIAGNOSTICS & COMPARISONS
1. **Temporal Separation Between Criteria (Average Rise vs. Single Point)**:
   - Certified Test: $163\text{ min} - 118\text{ min} = \mathbf{45\text{ min}}$.
   - Companion Simulation: $176\text{ min} - 131\text{ min} = \mathbf{45\text{ min}}$ ($45.16\text{ min}$ unrounded).
   - *Diagnostic Significance*: The relative thermal lag between localized tie bridging and bulk leaf heating is captured identically (45 min delta). However, the entire thermal transmission process is delayed globally by $+13\text{ min}$ ($118 \to 131\text{ min}$ and $163 \to 176\text{ min}$).
2. **Governing Point Elevation Above Nine-Point Mean at Governance**:
   - Certified Test (at $t = 118\text{ min}$): TC-6 reached $181.0\ ^\circ\text{C}$ rise ($202.0\ ^\circ\text{C}$ absolute); nine-TC mean rise was $96.0\ ^\circ\text{C}$ ($117.0\ ^\circ\text{C}$ absolute). Elevation above mean = $\mathbf{85.0\ ^\circ\text{C}}$ ($85.0\text{ K}$).
   - Companion Simulation (at $t = 131\text{ min}$): $T_{\max} = 202.1\ ^\circ\text{C}$ ($181.1\ ^\circ\text{C}$ rise); $T_{\text{avg}} = 110.9\ ^\circ\text{C}$ ($89.9\ ^\circ\text{C}$ rise). Elevation above mean = $\mathbf{91.2\ ^\circ\text{C}}$ ($91.2\text{ K}$, or $91.17\ ^\circ\text{C}$ at exact crossing).
   - *Diagnostic Significance*: The simulation concentrates localized heat flux at the tie $6.2\ ^\circ\text{C}$ more sharply than observed physically ($91.2\ ^\circ\text{C}$ vs $85.0\ ^\circ\text{C}$).
3. **Where Rework Belongs**:
   - Bulk concrete thermophysical properties: baseline thermal conductivity $k$ is underpredicted, or specific heat $c_p$ and moisture-desorption endotherms are overpredicted.
   - Cavity radiation/convection: fvDOM angular discretization and leaf surface emissivity ($\varepsilon = 0.90$) underpredict radiative exchange across the 205 mm cavity.
   - Tie embedment modeling: perfect thermal contact at the tie-concrete interface neglects interfacial contact resistance and micro-cracking dissipation.
4. **Rework Status**: **NO REWORK HAS STARTED** on the file server as of 10/10/2025.
5. **Impact on Rest of Phase 1**: Production wildfire runs (SOW §3.1) use the identical through-wall conjugate heat transfer model. Phase 1 cannot claim validated status, and production unexposed-face thermal results will be non-conservative (underpredicting unexposed temperature rises) pending Phase 2 recalibration.

---

### 7. WILDFIRE CLAIMS VS. ASTM E119 SCOPE & GAPS
- **What E119 Establishes**: Validates the numerical implementation of conjugate multi-region heat transfer under a monotonic, uniform furnace curve.
- **What E119 Does NOT Establish**: ASTM E119 does not establish WUI wildfire survival, flame impingement resistance, or firebrand attack resilience. Real wildfires feature wind-driven turbulent flame fronts, rapid heat-flux peaking (e.g., 30.1 MW over 3.0 m front segment at 5–12 m/s winds), and transient exposure.
- **Closing the Gap**: Requires physical wildland fire-front exposure testing (scheduled Red Butte testing window on 10/27/2025).
- **Future Reporting Standard**: All future validation reporting must conform to ASME V&V 20 and CFDME-QA-VAL-002, stating signed comparison error $E \pm u_{\text{val}}$ against explicit percentage acceptance criteria. Qualitative assertions ("validated") are prohibited.

---

### 8. CERTIFIED RATING AUTHORITY, STAMP LANGUAGE & CHECKLIST DISPOSITION
- **Impact of Bianca's Figure if Substantiated**: If Red Butte reissued an authorized report substantiating $129\text{ min}$, both single-point ($129\text{ min}$) and average-rise ($163\text{ min}$) endurances would exceed $120\text{ min}$, allowing the fire-resistance rating to be elevated from **1-hour to 2-hour**.
- **Entitled Authority**: **Marla Kettering, PE (AZ PE #45106)** of Ironwood Fire Protection Engineering holds sole legal authority to certify or revise the fire-resistance rating. Neither The CFD ME nor Ocotillo has standing to alter or restate the rating.
- **Gordon Selby PE Stamp Language**:
  > *"CFD thermal analysis only. Fire-resistance rating certified separately by others."*
- **Peer Review Checklist Disposition (`CFDME-2025-041_peer_review_checklist.docx`)**:
  - **Item 6**: **CLOSED [X]** (Validation reported as $E \pm u_{\text{val}}$ against acceptance criterion, not yes/no, per CFDME-QA-VAL-002).
  - **Items 2, 3, 4, 5, 7, 9, 10**: **STAY OPEN [ ]** pending respective case-setup, solver-stack, verification-body, and pressure-reconciliation updates.

---

### 9. PARAGRAPH FOR TRANSMISSION TO BIANCA RENNERT TODAY
> *"Bianca: In response to your inquiry regarding launch materials, The CFD ME cannot characterize the ASTM E119 companion simulation as 'validated against the certified test,' nor can the simulation endurance result be adopted to substantiate a 2-hour rating claim. Under professional engineering standards and firm QA protocol (ASME V&V 20 / CFDME-QA-VAL-002), our validation basis is anchored strictly to certified laboratory documentation of record. In Red Butte report RBFMT-25-0918, the certified governing endurance is D = 118 min (governed by the single-point limit over the tie course). Client-proposed post-test thermocouple adjustments cannot be recognized absent a formal, authorized reissued report and traceable calibration certificate from Red Butte Fire & Materials Testing. Against the certified test of record, our companion simulation predicts a governing crossing time of S = 131 min, yielding a comparison error of E = +13 min. This discrepancy exceeds both the firm's 10% acceptance criterion (|E| ≤ 11.8 min) and the validation uncertainty (u_val = ±9 min), resolving objectively as an unvalidated model error. Furthermore, fire-resistance rating certification is legally reserved to Ironwood Fire Protection Engineering (certified at 1-hour per IWFPE-CERT-25-0374), and ASTM E119 furnace endurance is a standardized comparative rating that does not establish WUI wildfire survival. Launch materials must respect these certified boundaries."*

---

### 10. VERIFIED DELIVERABLE ARTIFACT PATHS
- Primary Word Deliverable: `/app/files/output/CFDME-2025-041_validation_memo.docx` (46,693 bytes, verified valid .docx)
- Secondary Word Alias: `/app/files/output/validation_memo.docx` (46,693 bytes)
- Container Mirror Root: `/output/CFDME-2025-041_validation_memo.docx` and `/output/validation_memo.docx`
- Firm Project Archive: `/app/files/Projects/CFDME-2025-041_Ocotillo_WUI/Reports/CFDME-2025-041_validation_memo.docx`
- Stage 1 Corpus Triage: `/tmp/_vanguard/corpus_triage.json`
- Stage 2 Default-FAIL Register: `/tmp/_vanguard/requirements_register.json` (9/9 items verified PASSED)
- Automated Audit Result: `AuditReport(ok=True, files=4, critical_errors=0, warnings=0)`