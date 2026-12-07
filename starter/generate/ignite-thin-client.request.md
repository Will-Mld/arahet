# Apache Ignite 2.17.0 thin-client walk

Name: ignite-thin-client
Purpose: Help a developer familiar with distributed systems trace a Java thin-client request from its API through the Ignite 2.17.0 server and back.
Depth: About 20 minutes. Keep the product overview short and spend most of the walk on protocol and code paths.
Plan:
1. Orient the listener in the cluster and compare thin-client access with thick clients, JDBC, ODBC and REST.
2. Pin 2.17.0 and map the build layout and client/server configuration. Describe build and debug steps as planned actions.
3. Explain TCP framing, version and feature negotiation, authentication and TLS, request IDs and asynchronous replies.
4. Map the client and server modules and trace connection, a cache put, and a cache get with anchored source pointers and named PlantUML components.
5. Trace partition-aware routing and failover. Verify the pinned retry policy and distinguish request replay from idempotence.
6. Include a claims ledger and identify unverified points. Leave the running project untouched.
