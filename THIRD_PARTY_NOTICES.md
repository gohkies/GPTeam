# Third-party notices

GPTeam uses ideas from the two projects below. Their licenses apply to the parts that come from them.

## day-trader-skill

https://github.com/Jakeschincariol/day-trader-skill, commit 3d0f4ef, MIT license.

These parts are based on it and rewritten for GPTeam:

- `src/trading/broker.py`: the rules on stops, position sizes, reward against risk, daily risk and trading hours (from `trader-risk` and `trader-budget`)
- `src/trading/analysis.py`: `try_plan`, which tries a plan on past moves (from `trader-timemachine`)
- `src/trading/sources.py`: reading quarterly results from the SEC's data (from `trader-analyst`)

```
MIT License

Copyright (c) 2026 Jake Schincariol

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## TradingAgents

https://github.com/TauricResearch/TradingAgents, commit d25ed95, Copyright 2026 Tauric Research, [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0).

`src/trading/research.py` and `track_record` in it follow its design: specialists who work in parallel, a challenge to each idea before anyone acts on it, and past decisions compared with the market before the next one. No code or prompts were copied.
