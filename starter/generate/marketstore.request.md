# MarketStore v4.1.23 code and architecture walk

Name: marketstore
Purpose: Help a developer familiar with time-series systems understand the MarketStore write, query and recovery paths before making a change.
Depth: Detailed source tour, with a short product overview. Pair code claims with anchored pointers and diagrams with named PlantUML components.
Plan:
1. Explain MarketStore's product scope and time-series data model. Pin v4.1.23 and map the packages, build and configuration.
2. Explain time buckets, year files, calculated record offsets, the catalog and the planner.
3. Trace startup wiring and a write through the executor and WAL. Diagram the write path and WAL states.
4. Trace a query through planning and file reads, then trace recovery, checkpoint and WAL rotation.
5. Trace replication, triggers and background workers. State the consistency and operational assumptions the pinned code supports.
6. Record implementation limits, unverified claims and open questions. Describe debug and test commands as planned actions.
