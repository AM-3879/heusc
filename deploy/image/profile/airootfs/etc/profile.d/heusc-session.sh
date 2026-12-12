# HEUSC: on the first virtual console, run the AI session in place of a prompt.
# If the session exits (crash, or the user closed it), fall back to a normal
# shell so the machine is never a black brick. Other TTYs are untouched.

if [ -z "${WAYLAND_DISPLAY:-}" ] && [ "$(tty)" = "/dev/tty1" ]; then
    /usr/local/bin/heusc-session || true
    echo
    echo "HEUSC session ended. Dropping to a shell."
    echo "Ctrl+Alt+F2..F6 for another console, or run: heusc-session"
fi
