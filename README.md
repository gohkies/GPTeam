<p align="center">
  <h1 align="center">GPTeam: Collaborative AI Agents</h1>
  <p align="center">
    <img src="https://img.shields.io/github/stars/101dotxyz/gpteam.svg?style=for-the-badge&">
    <img src="https://img.shields.io/github/license/101dotxyz/gpteam.svg?style=for-the-badge&">
    <br />
  <a href="https://github.com/101dotxyz/gpteam/issues"><b>Report Bug</b></a>
   | 
  <a href="https://www.youtube.com/watch?v=cIxhI1d6NsM"><b>Video Demo</b></a>
  
  </p>
    <div align="center">
    <img src="assets/gpteam.png" alt="GPTeam" width="400" height="267" />
  </div>
</p>

## About GPTeam

GPTeam runs a small team of AI agents that talk to each other, remember things and work towards shared goals. In this fork the team is a trading desk.

**All trading is simulated.** The desk uses pretend money and made-up prices, and no code here connects to a broker. The made-up prices are noise, so a profit in this simulation says nothing about how the agents would do in a real market.

## The trading desk

| Agent | Job | Special permission |
| --- | --- | --- |
| Maya | Studies the market data and shares ideas | None |
| Theo | Turns ideas into trade proposals | `propose-trade` |
| Iris | Checks each proposal and approves or rejects it | `review-trade` |

A trade happens only when one agent proposes it and a different one approves it. The account then applies its limits in code (`src/trading/broker.py`), so the agents can't talk their way past them. The limits are checked when a trade is proposed and again when it is approved:

- At most 25% of the account in one instrument, and at most 80% invested in total
- No more buying for the day (UTC) after a 3% loss
- No short selling and no borrowing
- Proposals expire after 30 minutes

Change the limits, the starting cash, the fees and the instruments under `trading` in `config.json`.

## Getting started

You need Python 3.11 to 3.13.

1. Clone the repository and move into it: `cd gpteam`
2. Run `python setup.py` to install everything and create the database
3. Put an OpenAI or Anthropic API key in `.env`
4. Start the desk with `poetry run world`, then watch it at http://127.0.0.1:5000

The agents call paid models. Each run stops after 500 model calls, which you can change with `MAX_MODEL_CALLS` in `.env`. `poetry run world --turbo` uses the cheaper model for everything.

## How it works

GPTeam employs separate agents, each equipped with a memory, that interact with one another using communication as a tool. The implementation of agent memory and reflection is inspired by [this research paper](https://arxiv.org/pdf/2304.03442.pdf). Agents move around the world and perform tasks in different locations, depending on what they are doing and where other agents are located. They can speak to eachother and collaborate on tasks, working in parallel towards common goals.

## Viewing Agents

The world is a busy place! To get a view of what different agents are doing whilst the world is running, you can visit the `agents/` folder where there is a txt file for each agent containing a summary of their current state.
## Changing the world

1. Change the agents, locations or trading settings in `config.json`
2. Reset the database: `poetry run db-reset`. This also starts a new paper account.
3. Run the world again: `poetry run world`

The original office comedy is in `worlds/office.json`. To run it, set `WORLD_CONFIG=./worlds/office.json` in `.env` and reset the database.

## Setting up the Discord Integration
Read through the dedicated [Discord setup docs](DISCORD.md)

## Choosing the models

With only an `ANTHROPIC_API_KEY`, the world uses Claude. With both keys it uses OpenAI, unless you run `poetry run world --claude`. The default models are in `src/utils/model_name.py`, and `SMART_MODEL` and `FAST_MODEL` in `.env` override them.

Claude Opus 5.6 needs an organization with 30-day data retention. If yours has zero data retention, set `SMART_MODEL=claude-opus-5-5`.

Without an OpenAI key, agents find memories and documents by matching words instead of meaning. Reset the database after you add or remove that key.

## Running the tests

`poetry run pytest`. The tests use made-up model replies, so they need no API key.

## Contributing

We enthusiastically welcome contributions to GPTeam! To contribute, please follow these steps:

1. Fork the project repository to your own account
2. Create a new branch for your changes
3. Implement your changes to the project code
4. Submit a pull request to the main project repository

We will review your pull request and provide feedback as necessary.

## License

Licensed under the [MIT license](LICENSE).
