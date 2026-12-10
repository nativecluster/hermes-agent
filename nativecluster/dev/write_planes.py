"""Writes the internet Hermes reaches into nc-app.json: one net.<plane>
permission each for Telegram, web search and the Skills Hub, and one for
each server of Hermes's MCP catalog, with the hosts nativecluster/mcp-hosts.json
recorded for it (dev/probe_mcp_hosts.py). NativeCluster's gate opens a
tunnel only to a host one of these names, so this list is all of Hermes's
internet. Run from the fork's root after a new probe:

    python3 -I nativecluster/dev/write_planes.py
"""
import json
import re

MANIFEST = "nativecluster/nc-app.json"

FIXED = [
    {"id": "net.telegram", "hosts": ["api.telegram.org", "setup.hermes-agent.nousresearch.com"],
     "what": "your messages to and from the Telegram bot you connect, and the files in them; and, when you "
             "set the bot up by its QR code, the bot's name, to Nous's setup service, which makes the bot "
             "and hands its key to Hermes once",
     "off_switch": "LB_HERMES_TELEGRAM"},
    # Discord's and Slack's servers change their names (a gateway to resume
    # on, a socket's own host): a name under each, written *.<name>
    # (NativeCluster 0.3.6). Voice in Discord is not here: it is UDP, which
    # the gate does not carry.
    {"id": "net.discord",
     "hosts": ["discord.com", "*.discord.gg", "cdn.discordapp.com", "media.discordapp.net"],
     "what": "your messages to and from the Discord bot you connect, and the files in them",
     "off_switch": "LB_HERMES_DISCORD"},
    {"id": "net.slack",
     "hosts": ["slack.com", "*.slack.com", "*.slack-files.com"],
     "what": "your messages to and from the Slack app you connect, and the files in them",
     "off_switch": "LB_HERMES_SLACK"},
    # Nous's hosted connectors (Pablo, 2026-10-24: "okay with gmail and
    # calendar for Nous' hosted connectors, i think they will improve the
    # product"): an account a person connects (Gmail, Google Calendar,
    # Slack...) is reached by Nous's connector service, once they sign in
    # to their Nous account (a device code; the account is for tools only:
    # Hermes's models are NativeCluster's). The connectors' logos are
    # Composio's, the service under Nous's connectors, which the page loads
    # by each connector's name (nc_main.py's page_policy).
    {"id": "net.nous",
     "hosts": ["portal.nousresearch.com", "connector-gateway.nousresearch.com", "logos.composio.dev"],
     "what": "your Nous account's sign-in, and what you ask of the accounts you connect through "
             "Nous's connectors (Gmail, Google Calendar and others) and their answers, which pass "
             "through Nous's connector service; and the names of the connectors you see, for their logos",
     "off_switch": "LB_HERMES_NOUS"},
    {"id": "net.search",
     # Search services only: never one that answers with a hosted model of
     # its own (Perplexity's Sonar), since all of Hermes's thinking is
     # NativeCluster's, on the group's own Macs.
     "hosts": ["mcp.exa.ai", "search.parallel.ai", "api.keenable.ai", "api.firecrawl.dev",
               "api.tavily.com", "api.search.brave.com"],
     "what": "the words Hermes searches the web for, and the addresses of pages it reads for you, "
             "to the search service set in its settings",
     "off_switch": "LB_HERMES_SEARCH"},
    # The Skills Hub's catalogs are Nous's docs site's (nousresearch.github.io),
    # and a card's picture is on GitHub, under any of its user-content names
    # (app/capabilities/catalog/catalog-data.ts's catalogImageUrl).
    {"id": "net.skills",
     "hosts": ["hermes-agent.nousresearch.com", "api.github.com", "github.com", "codeload.github.com",
               "raw.githubusercontent.com", "objects.githubusercontent.com", "*.githubusercontent.com",
               "nousresearch.github.io", "skills.sh", "www.skills.sh",
               "clawhub.ai", "chat-agents.lobehub.com", "browse.sh"],
     "what": "the names of skills you look for or install from the Skills Hub",
     "off_switch": "LB_HERMES_SKILLS"},
]

# How each catalog server is named to people where its own name is not.
LABELS = {
    "aws-knowledge": "AWS Knowledge", "betterstack": "Better Stack", "circleci": "CircleCI",
    "clickup": "ClickUp", "comfy-cloud": "Comfy Cloud", "deepwiki": "DeepWiki", "gitlab": "GitLab",
    "hugging_face": "Hugging Face", "microsoft-learn": "Microsoft Learn", "motherduck": "MotherDuck",
    "paypal": "PayPal", "prisma-postgres": "Prisma Postgres", "twelve-data": "Twelve Data",
    "twilio-docs": "Twilio Docs", "wordpress-com": "WordPress.com",
}


def label(name):
    return LABELS.get(name) or name.replace("-", " ").replace("_", " ").title()


def plane(name):
    pid = "net." + re.sub(r"[^a-z0-9]", "", name.lower())
    assert re.fullmatch(r"net\.[a-z][a-z0-9]{1,31}", pid), pid
    # Paralegal's three named planes are each person's own: never one of these.
    assert pid not in ("net.casesearch", "net.google", "net.microsoft"), pid
    return pid


DIGITS = "ZERO ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE".split()


def off_switch(pid):
    """The plane's off switch: LB_ and capitals only (spec/nc-app.v1), so a
    digit is spelled (net.context7: LB_HERMES_CONTEXT_SEVEN)."""
    name = "".join("_" + DIGITS[int(c)] if c.isdigit() else c for c in pid[4:].upper())
    out = "LB_HERMES_" + name
    assert re.fullmatch(r"LB_[A-Z_]+", out), out
    return out


def main():
    servers = json.load(open("nativecluster/mcp-hosts.json", encoding="utf-8"))["servers"]
    m = json.load(open(MANIFEST, encoding="utf-8"))
    perms = [p for p in m["permissions"] if not p["id"].startswith("net.")]
    perms += FIXED
    for s in sorted(servers, key=lambda s: s["name"]):
        name = label(s["name"])
        what = (f"what you ask Hermes to do in your {name} account once you connect it, and what {name} sends back"
                if s["auth"] == "oauth" else f"the questions Hermes asks {name}'s tools for you")
        pid = plane(s["name"])
        perms.append({"id": pid, "hosts": s["hermes"], "what": what, "off_switch": off_switch(pid)})
    ids = [p["id"] for p in perms]
    assert len(ids) == len(set(ids)), "two planes share an id"
    m["permissions"] = perms
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
        f.write("\n")
    print(f"{MANIFEST}: {sum(1 for p in perms if p['id'].startswith('net.'))} planes, "
          f"{len({h for p in perms for h in p.get('hosts', [])})} hosts")


main()
