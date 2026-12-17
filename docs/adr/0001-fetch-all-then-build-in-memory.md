# Fetch the whole result set, then build Outputs in memory

The old exporter read Oracle in batches and wrote each batch as it went. Writing is slow, so the Oracle session stayed open for the whole export and was killed by the active-session timeout. The server also has too little disk to stage large files.

We decided to fetch the entire result set into a pandas DataFrame in one go and close the Oracle connection immediately. The Excel and JSON Outputs are then built purely in RAM. This makes Oracle time equal to fetch time and avoids disk staging. The cost is that the whole data set and the workbook sit in memory at once, which caps how many rows can be exported.

That cap is intentional. Measuring it is what Ramp Tests are for. Don't "optimise" this back into streaming or batching without revisiting why it was chosen.
