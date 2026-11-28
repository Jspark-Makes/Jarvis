"""PC tools. Every module is independent and every tool declares its safety level.

    system info / health      -> sysinfo.py, health.py      (Level 1)
    disk analyzer             -> disk.py                    (Level 1 scan)
    duplicate finder          -> duplicates.py              (Level 1 scan)
    smart cleanup             -> cleanup.py                 (preview L1, delete L2)
    startup manager           -> startup.py                 (list L1, toggle L2)
    security centre           -> security.py                (read L1, change L3)
    process control           -> processes.py               (list L1, stop L2)
"""
