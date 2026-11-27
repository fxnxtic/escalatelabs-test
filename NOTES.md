### Assumptions
- Physical line numbers include blank lines, and A’s header is BOM-prefixed
- Ticker normalization must merge across brokers (strip .XX, trim, uppercase)
- Convert to UTC before choosing the FX date
- Frankfurter rates are inverted and must fall back to the latest earlier date

### What's do next
CLI interface targets to exactly test conditions, real instrument need to be extended for real use cases I think.

### Time spent
Pure work time - 1h 30 min, real total time - 3h approximately.
