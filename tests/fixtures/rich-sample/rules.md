# Rules for every step

1. decisions.toml wins over these rules, and these rules win over a step file.
2. Lamps follow D1 b everywhere; the fog follows D2 a+c.
3. Every step commits once, with its tests green, and names its step in the commit.
4. Nothing outside may_change is edited; the .meta file of a listed file may change with it.
