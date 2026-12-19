# Third-party libraries (NFR-LEG-001)

| Library | Used for | Licence | Shipped in the .exe |
|---|---|---|---|
| psutil | processes, CPU, memory, network adapters | BSD-3-Clause | yes |
| pywin32 | Win32 and COM access, including WMI queries | PSF | yes |
| aiohttp | async HTTP for `update-kb` | Apache-2.0 | yes |
| beautifulsoup4 | HTML parsing for `update-kb` | MIT | yes |
| pytest, pytest-cov | tests | MIT | no |
| flake8 | style checks | MIT | no |
| PyInstaller | building the .exe | GPL-2.0 with bootloader exception, which allows distributing the built program under our own licence | no (build tool only) |

Licences are listed from each project's published licence; confirm them on PyPI before the v1.0.0 release and whenever versions change.
