"""MeshCore repeater chain planner."""

# Version of the planning engine, shown in reports and in the web app. Bump it whenever a change can
# alter the recommended chains (thresholds, empirical losses, search key order, candidate, access or
# radio rules) and add a line to "Versioni del motore" in README.md. MAJOR: new criteria or physics;
# MINOR: parameter tweaks. UI, wording and performance changes with identical results do not bump it.
ENGINE_VERSION = "5.2"
