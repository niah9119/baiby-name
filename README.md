
# BaibyName

## Running locally

Start the database and the app:

```bash
docker compose up -d   # Postgres on localhost:5432
./mvnw spring-boot:run
```

The app creates the database schema on first start: Flyway (run by Spring Boot
on startup) applies every migration under `src/main/resources/db/migration` in
order. Flyway is the sole owner of the schema, so the compose file mounts only
the data volume — do not mount the migrations into Postgres'
`/docker-entrypoint-initdb.d`, which would run them in alphabetical order
(`V10__…` before `V1__…`) and fail on an empty volume.

## System description

BaibyName is a system that will help a user in selecting a name for his/her baby.
User interface should be a web interface that should work on laptops, surf pads and mobile phones.
Backend should be a database with names categorized in different ways.
The database needs to be populated with all these names. And also categorized.
I think I want a locally running LLM to assist the user when choosing a name.
I'm not yet sure how the selection process should work... 
I think that the user should first try to narrow name scope by answering some questions from LLM and maybe also
select among a bunch of categories.
I also want LLM to state if name works together with the family name, if sounds good when you say the complete name.
I'm planning to use LLM Gemma-4 (google/gemma-4-26B-A4B-it) 

## Categories
### Sex
Boy or Girl
### Country (Multi select) Think we start with Sweden, Norway, Denmark, England and USA.
If selecting Sweden, names common in Sweden should be input to LLM
### Celebrity (has sub categories)
If a famous person has the name (Ex Leo Messi)
#### Royalty
If a royal person has the name (Ex King Charles)
#### Movie star
If a movie start has the name (Ex Marilyn Monroe)
#### Sports star
If a sports star has the name (Ex Michael Jordan)
### Common lately
If the name has been chosen by many people the last couple of years
### Uncommon lately
If not many people have chosen the name lately



