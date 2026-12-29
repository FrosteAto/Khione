# fix for screen readers
if grep -Fqa 'accessibility=' /proc/cmdline &> /dev/null; then
    setopt SINGLE_LINE_ZLE
fi

~/.automated_script.sh

if [[ $(tty) == "/dev/tty1" ]] && ! grep -Fqa 'script=' /proc/cmdline; then
    # khione.text is the start menu's text mode. The screen reader reads text, not windows.
    if grep -Eqa 'khione\.text|accessibility=' /proc/cmdline; then
        /root/start-install.sh
    else
        /root/start-windows.sh
    fi
fi
