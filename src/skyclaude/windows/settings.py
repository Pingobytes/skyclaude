"""Pages of Windows Settings: address, name and search words. Opening a page changes nothing."""
from __future__ import annotations

import os
from pathlib import Path

from ..linux.settings import Page, named

PAGES = """
display|Display|Monitors, brightness, night light and resolution|screen,monitor,resolution,brightness,scale,refresh rate,orientation
nightlight|Night light|Warmer colors at night|blue light,warm colors
sound|Sound|Volume, speakers and microphones|audio,volume,speaker,headphones,output device,input device
apps-volume|Volume mixer|Volume of each app|app volume,mixer
notifications|Notifications|Alerts from apps and system|alerts,banners
quiethours|Focus|Do not disturb and focus sessions|do not disturb,focus assist
powersleep|Power & battery|Sleep, battery use and power mode|sleep,battery,power mode,energy
storagesense|Storage|Disk space and storage sense|disk space,free space,clean up
multitasking|Multitasking|Snap windows and desktops|snap windows,virtual desktops
remotedesktop|Remote Desktop|Use this computer from another one|remote access
clipboard|Clipboard|Clipboard history and sync|copy history
about|About|Device specifications and Windows version|device name,rename this pc,specs,windows version,system information
bluetooth|Bluetooth & devices|Bluetooth and connected devices|bluetooth,headset,pair a device
printers|Printers & scanners|Printers and scanners|printer,scanner
mousetouchpad|Mouse|Pointer speed, buttons and scrolling|pointer speed,mouse speed,scrolling,primary button
devices-touchpad|Touchpad|Touchpad gestures and sensitivity|trackpad,gestures
typing|Typing|Spelling, suggestions and autocorrect|autocorrect,spell check
autoplay|AutoPlay|What happens when you plug in a drive|usb drive
network-status|Network & internet|Connection and data usage|internet,connection
network-wifi|Wi-Fi|Wireless networks|wifi,wireless,wlan
network-ethernet|Ethernet|Wired network|lan,wired,ip address
network-vpn|VPN|Virtual private networks|vpn
network-mobilehotspot|Mobile hotspot|Share the internet connection|hotspot,tethering
network-airplanemode|Airplane mode|Stop all wireless communication|flight mode
network-proxy|Proxy|Proxy server|proxy server
personalization-background|Background|Picture of the desktop|wallpaper,desktop picture
personalization-colors|Colors|Accent color, dark mode and transparency|dark mode,light mode,accent color,theme color
themes|Themes|Desktop themes, icons and cursors|theme
lockscreen|Lock screen|Picture and apps on the lock screen|lock screen picture
personalization-start|Start|Layout of the Start menu|start menu
taskbar|Taskbar|Icons and behavior of the taskbar|task bar,hide taskbar,system tray
fonts|Fonts|Installed fonts|install font,typeface
appsfeatures|Installed apps|Uninstall and manage apps|uninstall,remove program,programs and features
defaultapps|Default apps|Which app opens a file or link|default browser,file type,default program
startupapps|Startup|Apps that start with Windows|autostart,start with windows
optionalfeatures|Optional features|Extra features of Windows|windows features
yourinfo|Your info|Your account and picture|account picture,profile picture
signinoptions|Sign-in options|Password, PIN and fingerprint|password,pin,fingerprint,face recognition,windows hello
otherusers|Other users|Add other people to this computer|add user,family
sync|Windows backup|Back up files, apps and preferences|backup,sync
dateandtime|Date & time|Clock and time zone|time zone,clock
regionlanguage|Language & region|Display language, keyboard layout and formats|keyboard layout,input language,date format,region
speech|Speech|Voice typing and speech language|speech language,voice
easeofaccess-display|Text size|Make the text bigger|bigger text,font size,larger text,text bigger
easeofaccess-visualeffects|Visual effects|Scroll bars, transparency and animations|animations,transparency effects
easeofaccess-mousepointer|Mouse pointer and touch|Size and color of the pointer|pointer size,cursor size,bigger cursor
easeofaccess-magnifier|Magnifier|Zoom the screen|zoom
easeofaccess-colorfilter|Color filters|Colors for color blindness|color blind,grayscale
easeofaccess-highcontrast|Contrast themes|High contrast|high contrast
easeofaccess-narrator|Narrator|Screen reader|screen reader
easeofaccess-closedcaptioning|Captions|Live captions and caption style|subtitles,live captions
easeofaccess-keyboard|Keyboard|Sticky keys and on-screen keyboard|sticky keys,on-screen keyboard
gaming-gamebar|Game Bar|Xbox Game Bar|xbox
gaming-gamemode|Game Mode|Better performance in games|performance in games
privacy|Privacy & security|Permissions and Windows Security|permissions
privacy-microphone|Microphone|Which apps can use the microphone|microphone access
privacy-webcam|Camera|Which apps can use the camera|webcam,camera access
privacy-location|Location|Which apps can use your location|gps,location access
windowsdefender|Windows Security|Virus protection and firewall|antivirus,defender,firewall,virus
findmydevice|Find my device|Find a lost computer|lost device
windowsupdate|Windows Update|Updates for Windows|update,updates,check for updates
recovery|Recovery|Reset this computer|reset this pc,restore
activation|Activation|Windows license|product key,license
troubleshoot|Troubleshoot|Find and fix problems|fix problems,troubleshooter
developers|For developers|Developer mode|developer mode
"""


def pages(_cache: Path) -> list[Page]:
    rows = [line.split("|") for line in PAGES.strip().splitlines()]
    return [Page(i, n, d, tuple(k.split(","))) for i, n, d, k in rows]


def show(page: Page) -> None:
    os.startfile(f"ms-settings:{page.id}")  # type: ignore[attr-defined]


__all__ = ["Page", "named", "pages", "show"]
