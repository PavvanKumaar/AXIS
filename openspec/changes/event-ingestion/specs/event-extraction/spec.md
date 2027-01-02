# Spec Delta

## Purpose

Turns pre-filtered news headlines into validated, versioned event records using an LLM with a strict JSON schema, within free-tier rate limits, so trade-policy and logistics disruptions can join the event tables.

## ADDED Requirements

### Requirement: Headlines are extracted in batches with a strict JSON schema
The system SHALL send pre-filtered headlines to Groq in batches of the configured size (default 10), with the configured model, a versioned prompt and a JSON schema in strict mode. Each batch answer SHALL hold exactly one result per article in the batch, keyed by the article's id.

#### Scenario: One batch
- **WHEN** 25 articles are pending and the batch size is 10
- **THEN** 3 requests are sent, holding 10, 10 and 5 headlines

#### Scenario: Missing article in an answer
- **WHEN** a batch answer has results for 9 of its 10 articles
- **THEN** the 9 valid results are kept and the missing article stays pending

### Requirement: Every answer is validated again before it is kept
Each result SHALL be checked against the event schema before it is landed: event type from the fixed list, country codes in the event country reference, commodity groups from the watched groups, policy status from announced, narrowed, widened, effective or lifted, dates in ISO format, and confidence between 0 and 1. An invalid result SHALL NOT be landed and its article SHALL stay pending.

#### Scenario: Unknown country code
- **WHEN** a result lists the countries `IDN` and `XXX`
- **THEN** the result is kept with `IDN` only and is marked as having dropped an unknown code
- **AND** the same applies to unknown codes in `affected_countries`

#### Scenario: Not JSON
- **WHEN** the model returns text that does not parse as the schema
- **THEN** nothing is landed for that batch, its articles stay pending, and the failure is counted in the run report

### Requirement: An article is either not relevant or one event
Each result SHALL either mark the article as not relevant or describe one event of a disruption type (export ban, import restriction, tariff, strike, port closure, conflict or shortage) with its countries, affected countries, commodity groups and, for policy types, a status and the date it applies from. Natural hazards SHALL be marked not relevant, because they come from GDACS and USGS.

#### Scenario: Export ban headline
- **WHEN** the headline is "Indonesia to ban palm oil exports from April 28"
- **THEN** the result is an export ban in `IDN` for the oils group, status announced, effective 28 April

#### Scenario: Earthquake headline
- **WHEN** the headline reports an earthquake in Taiwan
- **THEN** the result marks it not relevant

### Requirement: Results name where a disruption starts and who it hits
A result's `countries` SHALL be where the disruption originates: the country that imposes the measure, or where the strike, closure, conflict or shortage happens. Its `affected_countries` SHALL be the countries the headline names as the target of the measure or as cut off from supply, and SHALL be empty when the headline names none, which means the measure applies to every buyer.

#### Scenario: Tariff between two countries
- **WHEN** the headline is "United States raises tariff on Chinese memory chips"
- **THEN** the result is a tariff with countries `USA` and affected countries `CHN`, for the chips group

#### Scenario: Measure on every buyer
- **WHEN** the headline is "Indonesia to ban palm oil exports from April 28"
- **THEN** the result has countries `IDN` and no affected countries

### Requirement: Results carry their provenance
Every landed result SHALL record the article id and URL, `model`, `prompt_version`, `extracted_at` and the `run_id`, and the model's confidence SHALL be stored as reported and labelled as the model's own estimate, not a calibrated probability.

#### Scenario: Prompt changed
- **WHEN** the prompt is edited and its version raised
- **THEN** results made after the change carry the new `prompt_version`, and earlier results keep the old one

### Requirement: Rate limits and failures leave articles pending
The extractor SHALL keep within the configured requests per minute, SHALL retry rate-limited or failed calls with backoff up to a configured number of tries, and SHALL leave articles it could not extract pending. A later run SHALL extract pending articles that are within the configured age (default 72 hours) and have no result for the current prompt version.

#### Scenario: Daily limit reached
- **WHEN** Groq refuses calls for the rest of the day in the middle of a run
- **THEN** the results already landed are kept, the remaining articles stay pending, and the run report shows how many are pending

#### Scenario: Picked up next run
- **WHEN** an article left pending is 10 hours old at the next run
- **THEN** it is extracted in that run before new articles

#### Scenario: Too old
- **WHEN** an article has been pending for more than 72 hours
- **THEN** it is no longer sent to the extractor and is counted as expired

### Requirement: Only public news goes to the LLM
The extractor SHALL send only the article id, headline, domain, language and seen date to the LLM, and SHALL send no user data, credentials or article text.

#### Scenario: Request body
- **WHEN** a batch request is sent
- **THEN** its body holds only the prompt, the schema and those article fields

### Requirement: The Groq key comes only from the environment
The extractor SHALL read the Groq key from `GROQ_API_KEY` in the environment and SHALL never write it to the lake, logs or reports. When the key is not set, extraction SHALL fail with a message naming the variable, before any request is sent.

#### Scenario: Key missing
- **WHEN** extraction runs with `GROQ_API_KEY` unset
- **THEN** no request is sent and the error says `GROQ_API_KEY` is not set

### Requirement: Extraction runs offline in tests and sample mode
The extractor SHALL be runnable against canned model answers with networking blocked, using the same validation and landing code as the live run.

#### Scenario: Sample extraction
- **WHEN** the sample run extracts the sample GDELT articles with networking blocked
- **THEN** the canned answers are validated and landed, with model and prompt version recorded
