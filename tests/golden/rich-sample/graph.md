# Plan graph: rich-sample

Order: A

## A: Harbor lights

```mermaid
flowchart LR
  step_REV_1["REV-1 Run 1 review and fix"]:::done
  step_T_3["T-3 Gulls on the pier"]:::open
  step_T_4["T-4 Tide table and harbor notes"]:::open
  step_REV_1 --> step_T_3
  step_T_3 --> step_T_4
  classDef done fill:#e6e6e6,stroke:#999,color:#555;
  classDef prog fill:#dbeafe,stroke:#1d4ed8;
  classDef wait fill:#fde68a,stroke:#b45309;
  classDef drop fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:3 3;
  classDef open fill:#fff,stroke:#333;
  classDef ext fill:#fff3cd,stroke:#b58900;
  classDef gate fill:#ede9fe,stroke:#6d28d9;
```

