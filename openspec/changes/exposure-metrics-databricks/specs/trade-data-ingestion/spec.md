# Spec Delta

## ADDED Requirements

### Requirement: Bodies are validated before landing
The system SHALL check every fetched body before writing it to the raw layer or the manifest: a JSON body SHALL parse, contain data and carry no error field, and a ZIP SHALL have a non-zero size and pass an archive integrity check. A body that fails SHALL not be landed, and its source SHALL fail with an error naming the period or release and the failed check.

#### Scenario: Empty Comtrade body
- **WHEN** a Comtrade data call for 2024-06 returns an empty body
- **THEN** no raw file or manifest entry is written for 2024-06, the run reports Comtrade as failed naming 2024-06, and the next run requests 2024-06 again

#### Scenario: Comtrade error payload
- **WHEN** a Comtrade response parses but carries an error field
- **THEN** nothing is landed for that period and the error text is in the failure message

#### Scenario: Truncated BACI ZIP
- **WHEN** a downloaded BACI release ZIP fails the archive integrity check
- **THEN** no raw file or manifest entry is written for that release and the run reports BACI as failed

### Requirement: Returned HS classification matches the request
The system SHALL compare the classification code returned in each Comtrade response with the HS edition it requested, and SHALL fail that period without landing it when they differ.

#### Scenario: Unexpected HS edition
- **WHEN** a Comtrade response for a period requested in HS 2022 reports a different classification code
- **THEN** the period is not landed and the run reports the mismatch, naming the requested and returned codes

## MODIFIED Requirements

### Requirement: Comtrade pulls India monthly imports only
The system SHALL request UN Comtrade monthly import data with India as reporter for the watched HS6 codes, and SHALL respect the free key's daily call quota by fetching only periods not already landed with the same release and code set. A period SHALL count as landed when the manifest has it with the same `lastReleased` and the same hash of the requested HS code set; otherwise it SHALL be fetched again.

#### Scenario: Already-landed period skipped
- **WHEN** a Comtrade pull is requested for periods 2024-05 and 2024-06 and 2024-05 is already landed with its current `lastReleased` and the current code set
- **THEN** only one data request is made, for 2024-06

#### Scenario: Revised period fetched again
- **WHEN** 2024-05 is landed and Comtrade's availability now shows a newer `lastReleased` for 2024-05
- **THEN** 2024-05 is fetched again and lands under its own run id, and the earlier file is unchanged

#### Scenario: Code set changed
- **WHEN** 2024-05 was landed for 12 watched codes and a 13th code is added to the watchlist
- **THEN** 2024-05 is fetched again with the new code set

#### Scenario: Missing key
- **WHEN** a live Comtrade pull runs and no subscription key is configured
- **THEN** the run fails with a message naming the missing setting and lands no files
