# reference-data Specification

## Purpose

Provides the country and commodity dimensions that every trade, event and exposure table joins to, so codes, names and commodity groups are consistent across AXIS.

## Requirements

### Requirement: Countries use ISO3 as the key
The system SHALL provide a country table with one row per country keyed by ISO 3166-1 alpha-3 code, holding the name, region, a representative latitude/longitude, and the numeric code each trade source uses for it.

#### Scenario: India resolves from a source code
- **WHEN** a BACI or Comtrade row uses the numeric code 699 for India
- **THEN** it resolves to the country row `IND`, name `India`

#### Scenario: Unknown source code
- **WHEN** a trade row uses a numeric country code with no mapping
- **THEN** the row is rejected into a rejects table with reason `unknown_country_code` and not silently dropped

### Requirement: Commodities are HS6 codes in three groups
The system SHALL provide a commodity table with one row per HS6 code, holding the 6-digit code, its official description, the HS revision it belongs to, and its AXIS group: `oils`, `pharma` or `chips`.

#### Scenario: Watched code has a group
- **WHEN** the commodity table is loaded
- **THEN** HS 151110 has group `oils` and the description given for 151110 in the BACI release's product code file

#### Scenario: Code format enforced
- **WHEN** a commodity row with code `15111` (5 digits) is loaded
- **THEN** loading fails, naming the invalid code

### Requirement: Watched commodity list is configuration
The system SHALL read the list of watched HS6 codes and their groups from one checked-in configuration file, so codes can be added without code changes.

#### Scenario: Adding a code
- **WHEN** HS 151211 is added to the watched list in configuration and the pipeline reruns
- **THEN** the commodity table includes HS 151211 and its trade rows are kept from then on

### Requirement: Dimensions carry load timestamps
Every reference row SHALL record when it was loaded (`ingested_at`) and the source and version it came from.

#### Scenario: Version recorded
- **WHEN** country codes are loaded from a BACI release's country file
- **THEN** each country row records source `baci` and that release identifier
