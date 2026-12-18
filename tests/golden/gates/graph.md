# Plan graph

Order: S1 → S2

## S1: Lanterns

```mermaid
flowchart LR
  step_T_1["T-1 Lantern frames"]:::done
  step_T_2["T-2 Three lantern models"]:::open
  step_T_3["T-3 Blue lantern glass"]:::wait
  step_T_4["T-4 Lantern hooks"]:::done
  step_T_5["T-5 Blue lantern hook cover"]:::open
  step_REV_1["REV-1 Run 2 review and fix"]:::open
  external_model_blue{{"model-blue (open)"}}:::gate
  step_T_1 --> step_T_2
  external_model_blue -. gate .-> step_T_2
  step_T_1 --> step_T_3
  step_T_3 --> step_T_5
  step_T_3 --> step_REV_1
  step_T_4 --> step_REV_1
  classDef done fill:#e6e6e6,stroke:#999,color:#555;
  classDef prog fill:#dbeafe,stroke:#1d4ed8;
  classDef wait fill:#fde68a,stroke:#b45309;
  classDef drop fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:3 3;
  classDef open fill:#fff,stroke:#333;
  classDef ext fill:#fff3cd,stroke:#b58900;
  classDef gate fill:#ede9fe,stroke:#6d28d9;
```

## S2: The package

```mermaid
flowchart LR
  step_T_2["T-2 Three lantern models"]:::open
  step_REV_1["REV-1 Run 2 review and fix"]:::open
  step_PACK["PACK The package"]:::open
  external_checklist_signed{{"checklist-signed (open)"}}:::gate
  external_field_measure{{"field-measure (open)"}}:::gate
  step_T_2 --> step_PACK
  step_REV_1 --> step_PACK
  external_checklist_signed -. gate .-> step_PACK
  external_field_measure -. gate .-> step_PACK
  classDef done fill:#e6e6e6,stroke:#999,color:#555;
  classDef prog fill:#dbeafe,stroke:#1d4ed8;
  classDef wait fill:#fde68a,stroke:#b45309;
  classDef drop fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:3 3;
  classDef open fill:#fff,stroke:#333;
  classDef ext fill:#fff3cd,stroke:#b58900;
  classDef gate fill:#ede9fe,stroke:#6d28d9;
```

