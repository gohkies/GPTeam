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

**All trading is simulated.** The desk uses pretend money, and no code here connects to a broker. It starts with real US stock prices, and it can also run on made-up ones. This is an experiment, not financial advice: a profit on paper doesn't mean the agents would make money.

## The trading desk

| Agent | Job | Special permission |
| --- | --- | --- |
| Maya | Studies the market and runs the research team | `research-stock` |
| Theo | Turns ideas into trade proposals | `propose-trade` |
| Iris | Checks each proposal and approves or rejects it | `review-trade` |

**Research.** When Maya picks a stock, analysts look at its prices, its company results and its news at the same time. Then one side argues for buying and the other against, each answers the other, and a chair rates the stock buy, hold or sell. This takes up to eight model calls per stock, and the result stands for four hours.

**Trade plans.** Every buy needs a stop (the price to give up at) and a target (the price to take the profit at). The code works out the number of shares from what would be lost at the stop. It also tries the plan on the stock's past daily moves, and Iris sees how often the target came first.

**Limits.** A trade happens only when one agent proposes it and a different one approves it. The account then applies its limits in code (`src/trading/broker.py`), so the agents can't talk their way past them. They are checked when a trade is proposed and again when it is approved:

- A buy needs research from the last four hours that rates the stock a buy
- A buy may lose at most 1% of the account at its stop, and must stand to gain at least 1.5 times that after costs
- At most three buys a day, with planned losses of at most 3% of the account together
- No more buying for the day (UTC) after a 3% loss
- At most 25% of the account in one stock, and at most 80% invested in total
- No short selling and no borrowing
- No buying in the first 15 or last 30 minutes of the trading day, and no trading on a price older than 15 minutes
- Proposals expire after 30 minutes

None of the limits holds back a sale. A sale only needs an open market and a current price.

To stop all buying at once, create an empty file called `STOP_TRADING` in the project folder. Delete it to allow buying again.

**Stops and targets.** While the program runs, it compares every position with its stop and target once a minute and sells when one is reached. When the program is off, nothing is watched. A price that jumps past the stop sells at the lower price, so a loss can be larger than planned.

**Learning from results.** Every closed trade is kept with its result, how the SPY fund moved over the same time, and a short lesson. The research team sees this record, and how its earlier ratings turned out, before it rates a stock again.

Change the limits, the starting cash, the fees and the stocks under `trading` in `config.json`. The stocks there are examples, not recommendations.

## Prices

| `prices` in `config.json` | What you get |
| --- | --- |
| `yahoo` (the default) | Real US stock prices, from Yahoo's free chart service. It is unofficial, so it can lag or stop working. Without a price, nothing is traded. |
| `simulated` | Made-up prices at any hour. They are noise, so results say nothing about a real market. |

With real prices, the agents wait while the US market is closed, and make no model calls. To try the desk at any time, run `poetry run world --simulated`. Each kind of prices has its own paper account.

The news comes from Yahoo. The company results come from the SEC, which only answers programs that say who runs them. Set `SEC_USER_AGENT` in `.env` to your name and email address to include them. Without it, the research says that nobody checked the results.

## Getting started

You need Python 3.11 to 3.13.

1. Clone the repository and move into it: `cd gpteam`
2. Run `python setup.py` to install everything and create the database
3. Put an OpenAI or Anthropic API key in `.env`
4. Start the desk with `poetry run world`, then watch it at http://127.0.0.1:5000. Add `--simulated` when the US market is closed.

The agents call paid models. Each run stops after 500 model calls, which you can change with `MAX_MODEL_CALLS` in `.env`. `poetry run world --turbo` uses the cheaper model for everything.

## How it works

GPTeam employs separate agents, each equipped with a memory, that interact with one another using communication as a tool. The implementation of agent memory and reflection is inspired by [this research paper](https://arxiv.org/pdf/2304.03442.pdf). Agents move around the world and perform tasks in different locations, depending on what they are doing and where other agents are located. They can speak to eachother and collaborate on tasks, working in parallel towards common goals.

## Viewing Agents

The world is a busy place! To get a view of what different agents are doing whilst the world is running, you can visit the `agents/` folder where there is a txt file for each agent containing a summary of their current state.
## Changing the world

1. Change the agents, locations or trading settings in `config.json`
2. Reset the database: `poetry run db-reset`. This also starts new paper accounts.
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

Licensed under the [MIT license](LICENSE). Parts are based on other projects, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
