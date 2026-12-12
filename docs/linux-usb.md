# Linux on a pen drive (IdeaPad Slim 5i, 16 GB) — tuned for an agent

You asked for a **bootable USB, no internal SSD changes, 16 GB RAM**. That's a
great setup for full control: your internal Windows drive is never touched, so
the whole Linux install is disposable. Reflash = factory reset.

The catch is that a pen drive has terrible random I/O. Follow the tuning below
and it's genuinely usable; skip it and the desktop will feel broken.

---

## 0. Hardware reality (IdeaPad Slim 5i)

- **iGPU only** (Intel Iris Xe). No CUDA.
- **16 GB RAM** → you can run a 3B model on CPU at a few tokens/sec, and the
  rest of the agent comfortably. Big models stay in the cloud.
- **USB-C** port is there, but you said you'd rather use a pen drive. Fine —
  just buy a *good* one (see below).

> If you ever change your mind: a USB-C **NVMe enclosure + small SSD** (~₹3–4k)
> turns this from "usable" into "feels native." Biggest single upgrade.

## 1. Pick the right pen drive

A ₹300 drive will make the OS feel broken. You want high random-write
performance:

- SanDisk Extreme Pro / Extreme Go
- Samsung BAR Plus / FIT Plus
- Kingston DataTraveler Max (USB 3.2)

Minimum **64 GB**, ideally **128 GB** (OS + models + breathing room). USB 3.x,
not 2.0.

## 2. Pick the distro

For a full install on a pen drive, lighter is better:

| Distro | Why |
|---|---|
| **Linux Mint Xfce** | Ubuntu LTS base, light, great hardware support, easy |
| **Xubuntu** | Same, slightly more modern |
| **Fedora Xfce spin** | Modern packages, good for dev |
| **MX Linux** | Debian-based, extremely light, built for older/low-spec |

**Recommended: Linux Mint Xfce.** Everything in this repo (Python 3.12, Ollama,
Docker) runs cleanly on it.

## 3. Write the ISO and install

1. Download the ISO.
2. Write it to the pen drive with **Rufus** (Windows) or **balenaEtcher**.
   - Rufus: GPT, UEFI, "DD mode" if prompted.
3. Reboot → **F12** on the IdeaPad for the boot menu → pick the USB.
4. In the live session, run the installer.
5. **Installation type:** "Erase disk" — but **verify the target is the USB**
   (`/dev/sdb` or similar), *not* your internal NVMe (`/dev/nvme0n1`).
   Run `lsblk` and check the size/transport before clicking install.
6. Create your user, enable **btrfs** if offered (Mint's default is ext4; btrfs
   gives you snapshots — worth it).

> ⚠️ **Secure Boot:** Mint supports it, but if the installer complains, disable
> Secure Boot in BIOS (F2). If Windows 11 is installed, disabling Secure Boot
> may make it ask for your **BitLocker recovery key** on next Windows boot —
> save it from your Microsoft account *before* you start.

## 4. Tune for a pen drive (the important part)

Open a terminal after first boot.

### 4a. Use zram instead of disk swap

Swap on a USB stick is slow and wears it out. zram keeps swap in RAM.

```bash
# Mint/Ubuntu
sudo apt update
sudo apt install zram-tools
sudo sed -i 's/^#\?ALGO=.*/ALGO=zstd/' /etc/default/zramswap
sudo sed -i 's/^#\?PERCENT=.*/PERCENT=50/' /etc/default/zramswap
sudo systemctl restart zramswap
```

Disable any on-disk swap:

```bash
sudo swapoff -a
sudo sed -i '/ swap / s/^/#/' /etc/fstab
```

### 4b. Mount options — cut writes

Edit `/etc/fstab` and add `noatime,commit=60` to your root `ext4`/`btrfs` entry:

```
UUID=xxxx  /  ext4  defaults,noatime,commit=60  0 1
```

### 4c. Put temp + browser cache in RAM

```bash
sudo systemctl enable --now tmpfs-tmp.mount 2>/dev/null || true
```

Or add to `/etc/fstab`:

```
tmpfs  /tmp  tmpfs  defaults,noatime,size=2G,mode=1777  0 0
```

Point your browser cache at `/tmp` (or use a RAM-backed profile) so it doesn't
hammer the stick.

### 4d. Reduce logging

```bash
sudo sed -i 's/^#\?Storage=.*/Storage=volatile/' /etc/systemd/journald.conf
sudo systemctl restart systemd-journald
```

### 4e. (Optional) swappiness for zram

```bash
echo 'vm.swappiness=100' | sudo tee /etc/sysctl.d/99-zram.conf
sudo sysctl --system
```

## 5. Install the agent control plane

```bash
sudo apt install -y python3-venv python3-pip git curl
git clone <this-repo> heusc && cd heusc

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python -m heusc show        # confirms it sees 16 GB + USB
python -m heusc serve       # http://127.0.0.1:8420
```

On a USB boot the UI will show a **"running from USB"** badge — that's your cue
that the tuning above matters.

### Ollama + a model that fits 16 GB without a GPU

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
```

Expect ~5–10 tokens/sec on CPU for the 3B. Good enough for planning and short
tasks; send screen-understanding to the cloud.

> Move Ollama's model store off the pen drive if you have space elsewhere:
> `export OLLAMA_MODELS=/some/other/disk/ollama` — models are written rarely
> but read often, and USB reads are slow on first load.

## 6. Daily-driver rules

- **Back up `~/.config/heusc/config.toml`** — it holds your pinned settings.
- Pen drives **wear out**. Assume 1–2 years. Keep a second one flashed as a
  spare, or export a snapshot (`sudo btrfs subvolume snapshot / /snapshots/...`).
- Don't run the agent with root unless the task needs it; a scoped user + a
  container is enough for v0.
- Never install to the internal drive by accident. `lsblk` before every
  destructive command. This is the one mistake that has no undo.

## 7. When you outgrow the pen drive

In rough order of impact:

1. **USB-C NVMe enclosure + SSD** — feels like an internal disk.
2. **A used mini-PC as a dedicated agent box** — leave it always on, run the
   brain 24/7, your laptop just connects.
3. **A GPU** (eGPU or desktop) — moves the models local and fast.

None of these are required for full control. They just make it pleasant.
