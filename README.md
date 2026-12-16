# Race Condition Vulnerability Assessment

## Experimental Results

The experiment was conducted in an isolated Docker environment using a Python Flask API, SQLite database, Redis service and a Python concurrency testing script.

The initial account balance was 1000 monetary units. The purchase price was 700 monetary units. A total of 20 concurrent HTTP requests were sent to the checkout endpoint.

### Vulnerable Implementation

All 20 requests successfully completed their purchases.

- Initial balance: 1000
- Successful transactions: 20
- Total purchase value: 14000
- Final balance: -13000
- Created orders: 20

The vulnerability occurred because multiple requests independently checked the same initial account balance before executing their debit operations.

This demonstrated a TOCTOU race condition classified as CWE-362.

### Mitigated Implementation

The checkout operation was modified to use SQLite's `BEGIN IMMEDIATE` transaction and a conditional balance update.

Results:

- Initial balance: 1000
- Successful transactions: 1
- Rejected transactions: 19
- Final balance: 300
- Created orders: 1

### Conclusion

The experiments demonstrated that concurrent requests can exploit a non-atomic balance validation and debit operation.

The mitigation successfully prevented overspending during the tested concurrent workload by serializing database write transactions and performing the balance validation as part of the conditional update.

The financial consistency invariant was preserved in the mitigated implementation.
