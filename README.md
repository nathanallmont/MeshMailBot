# 📬 MeshMailBot

**Your mate's node is off. Your message was brilliant. Now what?**

Leave it with the bot:

> 🧑 `to sam: pub at 8, bring the ladder`
>
> 🤖 Kept for Sam (a1b2). I'll deliver it when I can reach them, and give up after 7 days.

Sam switches on, and there it is:

> 🤖 Nathan, 23 Dec 14:05: pub at 8, bring the ladder

And you get told:

> 🤖 Delivered to Sam

A tiny post office for your [MeshCore](https://meshcore.co.uk) mesh. No internet, no accounts, no stamps. 📡

Made by [Nathan](https://github.com/nathanallmont), who also made [MeshNameBot](https://github.com/nathanallmont/MeshNameBot).

## 💬 Post something

Any MeshCore node will do. Send the bot a direct message:

| Send | And it will |
| --- | --- |
| ✏️ `to sam: hello` | Keep your message and deliver it when Sam is back |
| 📥 `mail` | Hand over anything waiting for you, right now |
| ❌ `cancel` | Bin your messages that haven't been delivered |
| 🚫 `no mail` | Refuse all mail for you. `yes mail` opens the letterbox again |
| 🤷 literally anything else | Remind you how this works |

Two Sams? It gives you a few digits of each one's key. Use those instead: `to a1b2: hello`.

## 🚚 How the post gets there

- **It tries straight away**, then after an hour, after six, and once a day. It also tries when it hears Sam's node, or when Sam sends `mail`.
- **"Delivered" means delivered.** Sam's node has confirmed it. Whether Sam has read it is between you and Sam.
- **Sam has to know the bot.** MeshCore only opens messages from nodes it has heard, so Sam's node needs to have picked up the bot's advert.
- **Now and then something arrives twice.** If the confirmation gets lost, the bot sends it again. Better twice than never.
- **After 7 days it gives up**, and tells you.

## 🤐 Can it keep a secret?

Mostly. Messages are encrypted over the air, both ways. But the bot has to hold them while it waits, so **whoever runs it could read them**. Don't post your PIN.

- A message is deleted the moment it's delivered, cancelled or a week old.
- Messages never go in the log, and the bot's own commands won't show them.

## 🧐 House rules

- 110 letters at most. Emoji count as 4 or more. Too long and it says so; it never cuts.
- 5 messages waiting from you, 10 for any one person, 200 in all.
- One reply every 10 seconds each. The airwaves are for sharing.
- Send it 3 bits of nonsense in an hour and it stops explaining itself. Real commands still work.

## 🚀 Get your own

Posting a message takes nothing special. Running the post office does: you'll need **banshee-v**.

### 🎩 What's banshee-v?

One LoRa radio normally means one MeshCore node. [banshee-v](https://github.com/nathanallmont/banshee-v) makes one radio act as several at once: your companion, a room server, a repeater and bots like this one, all sharing it politely so nobody hogs the airwaves. It runs on a small Linux system with a LoRa board plugged in, and you manage it from a web page. It's free, open source, and also by Nathan.

👉 **[Get banshee-v](https://github.com/nathanallmont/banshee-v#install-and-update)** · [How apps like this one plug in](https://github.com/nathanallmont/banshee-v/blob/main/APP-INTERFACE.md)

Use its latest code from the main branch: version 0.3.0 can't yet tell a bot what was delivered.

### 🤖 Then add the bot

On the same system, with Python 3.11 or newer:

1. On banshee-v's admin screen choose **Add role**, kind **App**, and give it a node name.
2. Then, with the name banshee-v gave the app:

```sh
git clone https://github.com/nathanallmont/MeshMailBot
cd MeshMailBot
sudo bash deploy/install.sh <app name>
```

That's it. It finds its own port and token. With only one app you can leave the name out.

To update, or after changing the app's port, run `git pull` and the install command again. If you make a new token, it picks it up by itself within about half a minute.

## 🔧 Running it

| Command | What it does |
| --- | --- |
| `sudo meshmailbot list` | How many messages are waiting, for whom and since when. Never what they say |
| `sudo meshmailbot remove <number>` | Removes one, by its number in the list |
| `journalctl -u meshmailbot` | The log. It never holds names, keys or messages |

To remove the bot, remove the app on the admin screen, then:

```sh
sudo systemctl disable --now meshmailbot
sudo rm -r /opt/meshmailbot /var/lib/meshmailbot /usr/local/bin/meshmailbot /etc/systemd/system/meshmailbot.service /etc/systemd/system/meshmailbot.service.d
sudo systemctl daemon-reload
sudo userdel meshmailbot
```

## 🛠️ Hacking on it

```sh
python -m venv .venv
.venv/bin/pip install --require-hashes --no-deps -r requirements-dev.lock
bash scripts/check.sh
```

## Licence

[MIT](LICENSE), copyright 2026 Nathan (nathanallmont).
