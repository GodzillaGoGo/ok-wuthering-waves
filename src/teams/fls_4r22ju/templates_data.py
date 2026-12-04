"""楽山 v1.0.0 的居合徽记与地空 E 模板。"""

import base64

import numpy as np

# ==================== 居合徽记模板 ====================
# 预求身回路条剑身上那两颗徽记(左 = 第 1 颗, 右 = 第 2 颗)。44x44 灰度, 取自 2560x1440 DVR 原片里一颗满的徽记。
# 离线验过(2K 原图 / 缩到 1080): 有徽记 0.91~1.00(录屏压缩后 0.86~0.96), 没有 <= 0.41, 渐隐那一两帧 0.5~0.8。
IAI_TPL_B64 = (
    'm7HDuo1RU2NeW1taV1ZUVFRVVVZWVlZWVldYWlteYGBiV1VUUFRdYWlra2vBu6p1PDg/aVdaWVdVVFJPTlBPTk1NTU5PUFNVVlpcXGBeWlZJ'
    'UEtPWlZVXZd3dlRVZD9pVmRXVVxYZU4xOTpAQ0hGOTZAQlRnZWdqal5ZXUNqVU15aWppYGljQmdsNV9ZTU5OQjNASFaJkqGsrq2mo39xSDku'
    'Q19qW1lfOXhsPGxmZmdoalgwiH44XF1eTUJJUYLM5enq6uvr6/L1/eCzlVZKRFFUU1kuiZYmX11hYGFcTjWhkkBUVVIxWZzb7ty0joNrX1NZ'
    'Z26Mp+nk0JxfRlJTWi6KpSZVW15fZWFKTdaoNEgzOZfR8cKOVEU+PkBCQ0RGRi1DaHXU/emFOyxGPKnZQlZaXV9oYUdQ1rVGP1u57cmESEJI'
    'XWVlZmdoaWxsYFZBOUuBy/afPDowudxPVVZZXGtjSFLUzFAvq+CtXiJPU1NVVVVbXVteYmJnZ2hmOzNXqf+vOFPY3V9KVVdZbWRJVNPVXjrf'
    'vzcnXFJbXl5dXVxYXltdYWZlWlZyVzIppeQ8ZebdZklTVldxa0xT0umEQYNHUGRfUl1kU2FhXlRIUFZUW2BrbWlkaz08gzyG2dxpTFNXVnNs'
    'TlLP6sdQUzp/f0tSX11WT0xTWFdQU01NUF5mZ1iAcEM9R7XZ2mhOV1pac21PUM7f7YImQLeSRFVVVl1oSkpggFxKXmNcUkxdT4irWx+C393X'
    'Zk5dXV5+bUxQztDUv1ZUw45RVURPZZ5sR2ORYUZllX5NOkhDksF4Q6Pw3tdmTmBeYIlwTl3E4Nnll0nimj9LSEFwlG5FbJVhOWyPakpSVkKk'
    '9VCD4eblxWQ2W11de1ZTcqro1uK3ZN+0M216V2GPc0drlGQ8d45PS3l8N67kc6vg5uyneF9KXGBqQmyEbfPR19O+5tpJZZJsTIR9UWCQZ02N'
    'e0Vfl3RVzdrB39vX8HKDjTxebmFDg4tO4NfO1Nzk93Q7g3BGgINXXY9lVZhuSGygP37h29vb2enRUYeUVFZ5ZSvFlUDK4+TN0uDq7jxermFM'
    'j2FYlV9gjFpmlWM+2fjV4djX48E8kMkrZIBcTNaWKJLp2Nna3+vvnDOAh0h6cleLXm92TIFxMoHp9NXY2NnemTqT1kpZhU9h5pkmWufk3d3h'
    '7O/7SUGRWF2IWoJggltaj0RG2vbv3tjf29VeNpjtbU6HRVzipDpSv9ve3+Ht8fq8MG95T4BlkGJ0WYJ5Nav/7Ovj2eLrtkczm/V4R4hAXN6t'
    'NEF44N/g5Ovx+fuaF4dgYW9zdXJlhy1+/vrs5+Pc2+drSjSb9HFEh0Be3a00TFCm5Obk6O3u/tx6LXmAcm5zenI5YfP/8+nl4t7poVdJNJz0'
    'cUaGP17ZsDNKQnHY6+Pl6uzx9elYXnmDdm5yeV7q9P/t5+Tk5tpsUEg0m/RzRIJAXNmwMzxTVafs5eXm6Oz3/+BnUn1/dm1y7f/z7e3n4+Pf'
    'j1dfSzOj8GhQiUlJzeBHS25iX8Ta5OXr7fXz/9iMa4F9hPfy+PT07/He+LJRU1xOOsHcSmWUVkO4411CYGFYSsns6+7x9PP7/+mrfkhk//Py'
    '8/Tz4vHeclFQbzNp8586YYVfPoL0qDdLZ1xEadDn8/Px9Ov5/+3qZzC98+zx8d/xyGVNVmBlL5v2dTNof15DXdnHTUlnYW9JWtXz8vHv8O7x'
    '9PT2gGHs6u/x+N5lNVdUa1hIxtBWTXmQW1MloPN6K21zbW5SV8Xk8/Tz9Pj7+vj32t3x5e+/UDNlYmNeRHPimDRXYXVbXDRU4LhLO1dVXlI7'
    'Q6r09PHv6t/u8/j38+Dv3TIsUE1tXz5Kv+JrQVdhdVtXSDOb75M1SklYcH6TzPjU5v3519vm7fLr1+jZspVqTUw8MIr3qERQVWFzXkhWXUfR'
    '44BVjJXE6O3g5rtqufnz6+Lb5Nnn0+Tn58yzk2l31dFHUFFSYXJjS1hxf8rw6OTk49nT0dTe45tBY7bP3unp6eff2tra3eXr8/bw152AWVNj'
    'cWFcVVFRd5G1xtbb5Ovs6d/b544+RU58qbXQ1N7h4uHg4MqxoI5xUEpKV2d0Y11WSUExPUJPX2VudX99dG5lYm9zWlU7VmhtdXd0c25tWlBI'
    'NTVSXGtobXhoZWNfX2BLUDY8Ny4sNT5IT1peXWJ0aVtoWlZLQTc2NT1IS1BRWGFnbG9ydmlqamxtZFlQRk6JkmNFKixIVlJQT1RWVlVKPiRD'
    'TmqJeHBNT1xkX2Vpa29zaGlpamxsZFtQO06a1Ni7iGhBPDUxMjIyMjhpla3i1axlT09bamhjZ2psb3JpaGhoaGloY1huQj1kxuH+18q4loWG'
    'hoeH2Ovz66hpNUNGW2hraGVqbG5vcGppaWhoaGhlZmZnUTo2Voyl2d3j6e3u8fHdvXxbOElXVFtmamppaWxvb3BwbGtqaGJmY2NeYl1bUz4z'
    'MVBUWWRqbW1ubjo5OEVQWGFiYmFjamhqbnBvb29ubm5vbWhmZGJkZWVgalxOQ0pGOzk4Ojs7PElXXF5kZWhmaGlsa25wcnFxcA=='
)
IAI_TPL = np.frombuffer(base64.b64decode(IAI_TPL_B64), np.uint8).reshape(44, 44)
_yy, _xx = np.mgrid[-20:20, -20:20]
IAI_DISK = (_xx ** 2 + _yy ** 2) < 20 ** 2

# ==================== E 图标空中/地面模板 ====================
# 绯雪在空中时 E(霜罚)图标是「人+竖月牙」(落华), 在地上是「人+横飘带」(白玉切)。48x48 灰度, 取自 2560x1440 DVR 原片
# (10-31 00:39 / 10-30 23:36 两局各几帧平均); 中间冷却数字那一条和左上角计数遮掉不比。离线验过 2K 和缩到 1080:
# 图标亮着时对的那张 0.89~1.00、另一张 0.44~0.59; 枯霜阶段图标变暗对的那张 0.6~0.9; 白闪那一两帧两张都低, 判不出来。
EAIR_TPL_G_B64 = (
    'q6qpuqqoqKebg4KCgoODg4ODg4OEg4J7cnR1d3l7fYCAgYKCgoGAf39+fn5+f39/qrjq5quoqKmkiYKCg4OEhIWGhoaHiId3ZmNlZWZpb3Z6foCB'
    'gICAgH9/fn19fn5/qtLZ6ayoqKiokYGCg4SEhYWGhoeHh4Z2aGZmZmdmZWdtdHl9f4CAf39+fn19fX1+qarP6KmnqKiplYGDhYaGhoaGhoaHh4V1'
    'ZmVmZ2dmZWVlZ2x0e35/f39+fn59fX1+p6bR6Kinp6eok4KFhoaHhoaGhYSFhoV0ZGRmZmdnZmVkZGZobXV/gX9+fn5+fX19p6fQ6Kmmp6eojYWG'
    'h4aGhoaFl6mkkod0ZWRkZGVlZWRkY2RlZmdyf4B/f35+fX1+pqfO56elp6ehiIaHh4eGhofR6NfLuZd0YmRjZGVlZWVkY2NkY2JkcHyAfn19fX6A'
    'pqeytaSmp6eUhoeGh4eIlrT7/Pv8/fW9ZWVjZGRkZGRkZGJiYmFhZG55fXx9fX2AnqalpaSloJOHhIWGhoaDpuHw897e7fv7z3JkYmNkZWVmZWJh'
    'YWFgYWRte319fX1+g46UlZSSioaEg4ODhYWGxdrWpIaHi7Pm/eahbmNkZXWdmH9lYWFhYGFib318fn19fn1+foKEhIOEg4ODhIWn/P366YaGhoZ6'
    'rOz79uDN2cd1Y2JiYWFhYWBgZHN9fX1+fHx9gYODg4ODg4KCgoPP9/f97oWFhYZ1YnCPqbKqg2RhYWJhYWFhYWFhYWh3fn5/fHx/g4SEg4ODgoKB'
    'goC299rrxIOFhYV0Y2RjY2NiYWBgYGBgYWBhYWFhYWJufH6AfX2DhIODg4KCg4OCgYGH3NO5r6aTgoRzYWFgYGBgYF9fXl1eXl5gYGBgYGBneoCA'
    'foCDhIODg4KBgoKCgYKFlceVvvv228SnnJ+hi3tnYlxeXGFma3F1fISJkpufmIR/f4GDhISDjZuptb3Dw8O5tNKj8vv85szWyMTT0uPdrazFycW9'
    'ta2lnZWKf3Vxbnd9gI67y+Lt+Pz79t3IwL28utPW++3i++isnpqWkZKfm21eXF1dXVxaWVpbW1xcXm57gom8+vz8/fz0xLq5ua+nqK7f/P33+++Y'
    'mamnpqqopJeKeWRaXFtaWltbW15hZG16hYaFouf8/vzpt7uvkYOJhYSp3/j79tCkhI2Zn6aop6imp6SJcF1YW1xfYWJkZWl2hYaGho3L+fz5xbuY'
    'hoR7jJ6bt+n7/vz61oVfaHOWoJycoaenqJt4Y2NhYWFjZWdyhoeGhoaFnuX778KkhYTe2azf+Kzl/f38+feNjeDZu+Xwp5mqqaqqnnthYmJiY2Rt'
    'hoeGhoaGhYi28PPBkpPHdH9z9enC/f395vbjp8VpcoXFqmZ/nKmrq66fYGNiYmNqhoiHhoaGhYWGkMDszouEgYVj8PjE/fz8p/Lu2bRobXDQoWRl'
    'aoOoqay4xXBmZWdsh4iHhoaGhoaGhYSNwNilgXyG/N7c+/iel/vx682UhKPJjWpqbG15pq6uw9x5bGtth4eGhoaGhoaGhYWEhImrrpvf6Kb3/MWE'
    'eL3z6eSqn9nDkm5ubm5vdKeusPXLa2ltiIeGh4aGhYWFhISEhISFhIzB0tPhzrfvsoSr3uzRqMLSvWlvbm5vb3qtr+n7oGpuiYmJiYmHhoWFhISE'
    'g4OEhrOLpOvY8/v70ISEuNPj6KXPzXhxb29vb26Us/T93G1wioqKi4qJh4eGhoWFhYOCq4p+pPHj6bXJz5eQopLa+Nrh0odzc3R1dHGF2f39+Xlx'
    'iouMjIuJiIiHhoaGhpfAj4iBw92oibT99pCEt4mapc7x24V5d3V1dHi8+v39+4d0iYyMjIqKiYiHh4eHhpzv4tbr9sOChrT87oR+m8PJwNHd3M6A'
    'fHt6jdn9/P79+HxziYyLi4qKiYmIh4eHiIB2f39+dXWChn6QhYGFgn+KiYR9w/msf5bQ9v39/f781XZ2iIuLi4uKiomIiIiJioqJhoWFhISEg4eC'
    'hoeIiYaFhIOEhsjd2fn9/f79/f37o3Z4iIqKi4uLiomIiIiIiIiIh4aGhYSFhYWGhoeHh4aHhYqlyPD7/f7+/v7+/fzPfXl5iIiKi4uLiYmIiIeI'
    'h4eHh4aGhYWFhYWGhoeGjKG73fP7/P39/v7+/v3+/eOHfHt5iYmLi6Pg1MW2o5eOioiGhoaGhYWJkqO2xNLp8vr9/f39/f3+/v7+/vz+4I6Cfnt6'
    'i4qKi4vV/Pr8/vv18u3n5+fo6u/3/P7+/v7+/f3+/f39/v7+/v7+/PnQjYKCfnx6jIuKi4qb8/v9/f39/f39/f39/f3+/v7+/v79/f39/f39/f39'
    '/v7987eKhoOAfnx6jIuLi4qIsPr+/f39/f39/f39/f39/f39/f39/f39/f39/f39/vzZmoiGhYJ+fXx7i4mLi4qKjsf8/v39/f39/f39/f39/f39'
    '/f39/f39/f39/P3856+OioiHhoOAfn59jIqKioqKi43O/v39/f3+/v7+/fz8/f38/v7+/f39/f38/Oi0kYyLi4qJhoSCgH59jYuLi4mJi4qNxvv8'
    '/f7+/v7+/f39/v38/fz69vv8/PvgsZCJiomKi4qIhoSDgoB9jo2Mi4mIiYyKh7v1/f3+/f39/Pr28OPW1M/b8Pny0qaIh4eHh4iIiomHiImGg4OB'
    'jY2Ni4uKiYmLioqayMrIv7mzppyircro9/744beUiYiIhoeHh4eHiIiHioyIhYWDjY2Mi4uLiYiIiomIi4eVq77L2ev3/Pz32raXioiLiIiIh4iI'
    'h4aGhoeHiImHhoWFjIyMjIuLioiHiIeIiouQsNf4+e7Xw6eTiIeHiIiJiIiHh4eHh4WEhIWFhoaFhYWFi4uMjIyNjIuJh4aGiIqKiYuSkIqJiYmJ'
    'iIiIiImJiIiIiIaEg4OEhISFhYWFhYWFjIyLjIyNjYuKiIaGh4iJioqLioqKiomJiIeHh4iKiYmHhYSDg4SEhISEg4SEhYWFjIyMi4yLiomKiIeH'
    'h4eHhoaIhoSEhIWEg4KBgoSFhIWEhIOEhIWFhYSEg4SFhYSD'
)
EAIR_TPL_A_B64 = (
    'rK2wvautq6icj46OjYyMi4uJhoaHiIZ9dnV1dnh7fHx7eXl4eHh4eHd3d3d2dXJyrrzr6K+trKunlJCQj46Ni4qHhYWIi4l3Z2NjZGZpb3R4eXp6'
    'eXl4d3Z2dnZ2dHJyr9Lc6LCtra2sm5GQjoyLiYaEg4SGiYh2ZmNiYmFhZGdrcHV5enl4dnV0dHV2dHJyr6/T6bOvr6+vnpCOjIuJh4SChISEhoZ1'
    'ZGRkY2JiZWZmZ2t0eXl3dnV0c3R1dHJxr6/U6bKwsLGxnImJiIeFhIKBgoSEg4iBg5SamJF1cmVlZWpsbXR2dnV0c3N0dHJxsK7T6bKxsLKsjoKD'
    'hYaFhIKBgYqqzOz7/Pz89ryWeWVlZ2tqbXBydXV0c3N0dHJwr67R6LKwsa6dg4GBhoeFhYSEsuv8/Pj38vHflJdxZ2ZlaWtsbm9vcXV0dHNzcnFw'
    'sLC5wbCxraOLg4KChIeGhKfm+eS9qJ6Hc2+Ck25oZ2dnbWxvcG9ub3FzdHNycnFwqa+wsq+toI6FhISDg4SLxPLInIeKjIx7bIWXbGZpZmZrbW9w'
    'cG9vb29ydHRzcnFwk5ygpJ6RhYKDhYWFhIbR2JeGhoaIjI5/ipurysCCaGttbnFxcG9vb29vcXR0c3FwkJCRj4SCg4KDiYWGidO0h4iFhYWIi5Gg'
    'npLy+/vMsNKIcXJxcHBvbm5ub3F0c3FxkZKRiYKCg4SUiIWIx6OEhYeGhIWHi6ipcY7j2/TB4P3VdHNzcXFwb29ubm9ydHJykZKOhYKEhJGRhoal'
    'o4GEgoaHhYSHo7aGcJ3m0/rok/jzd3V0c3Jwb29ubW5wc3NykY+GgoKEi6WIhpKsh4SEgoKFhYWctJSvpaDquLaWkvv1fHV0c3JycXBvbm1ucnVz'
    'kIyCgoOFqZWGh56HhoWFhIOEhpyyj4/5/Pz9+q531fvQeHh2dHRzcnFwb29ucHV0j4eBgoSSsIaHh4qFhoaGhoSBmreThcP7/fz68Prd+92VeIqi'
    'eXV0c3JycHBvcHV1jYSCg4auooaIh4aFh4eGh4Wj6tfJ2fX9/Pv6sKry+ql6eH3dhnV0dHRycXBwcHR2ioGBgZC5jIaHh4aFhoeFhYu2wKS69/39'
    'zpGEeNfFxfXmtXi1r3R0dHRzcnJxcXN2iIGCgaWyh4aHhoaFhYWDhpe0qKbb/Pz9y21wovzdfYe22eTT3nZ0dHRzc3JycnJ2h4KChLWnhoaHhoWD'
    'iYqQ4ebk7/nz5+375nNxw+WdfXhve4nE0JNzdHNzc3NzcnN2h4SDkbmjhYaGhn+jxaKJ4O/46eLm+er86Xdy1PKmmaa9vqfAysKSdHNzc3NzcnJ3'
    'hoWEnbyghYSCi7fExaKeuPPxzeHp+ur7w3d20ON3c37eyHZ6nNWydHJycnJycnJ3h4aFprqhhoWCqJubxbCqfcD029a1166Ib3h4vvR9doHzxG10'
    'geCMc3FycXJycXJ3iYeGrLqjhISEf4Cbw6uNe7/f2PTAx6Fydnl5meqmdZfku5CImM6ucnJycXFxcXJ3ioiHr7mmg4ODhIKbwrCQkMrNy/nYyaJ2'
    'eHl6j6PWcrDEup2ZpsLOcnFycXFwcXF2ioiHsbqshIKBg4KawrChqMvNksji3qJ4d3d5j4iMpbHKqnyJnsnhe3JycXFwcHB1i4iIsru1h4KBgYGa'
    'w7C8rsKsfYzD976CeXZ3j4h1kKTKm3Z1jMbglHNycnFwb29zi4mJsLu6mYWCgYCaxbnCp6ajf4ib7NzhtHpzkZ6Ffp7Gm3R0gMLKvnVzcnFwb29z'
    'jIiKqrq8r4aDgn+ax77BnZ6ehISUxdD73ox6y+eqfI/RqW5wmsKi5nlzcXFwb29zj4iKnrO8uJOCgn6b0sCwi6qthHiVwbLa8oJ3yOXMmpu4x6mr'
    'v5x76ZB0cnJxcHB0kYmIk6m8u7GGgX99n6SHdnNxdndxbGyC4pB1eHtqb3Ftd4OEe4iS0LBycnJxcHF2koqGiZy5u72jgn+fs4p5eXl6eXl2dnV1'
    'oHx0dXNycnJzdHN1kbCRrtVycnJxcXN4k4yHh5Onuru5mYq2j3l4d3d3d3d2dXV2dHVzdHNzcnJyc3mcs5SHjvV7cnJyc3Z6lo+Ih4uTuLi4uKCP'
    'enp4d3V2dnZ2dnV1dHR0dHNzcnNzhaqxjZWvjO2YcnJzdXp8lZKLiIaCpLi4uLipinl5eHZ2dnV1dXV1dHR0c3NzdYOhs6CSpbKxlte3cnJyd3t8'
    'lJSOiIaDiLS4t7e2tKOKe3h3dnZ2dXV0c3NzdIGSpbGupaWxsbC0y8DNc3JyeXx8kpKPi4iFhJG4t7e2tLWzsqKRjIWCg4OGi4+eqrGysbCwr6+w'
    'sb3p9rHnc3J3fX19j5CPi4iGg4CkuLe1tbS0tLW0tLWysLKysrKxsbGxsbGxr7Cy0PX9+qP2enR7fH19jY6OjImGg4GGrL21tLOztLOztLSzsrKx'
    'sbGxsrGxsLKyr8Pp+/39+5/yi3l9fX19i4uMjIiGhIKBgaLQubOzs7Ozs7OzsrGxsrKysbKysa/E5fn9/f387Ivcm3x9fn19ioqKioiIhYF/fHuR'
    '0dG6sbSzs7K0srKysrKysrK91Ov7/f38/fvKf3LEoX1+fn19iImJiYiIhoKAfnp5eq/p59LFvrq3tre6ur/N2e36/f7+/v374JtzcnS3mHx9fXx8'
    'iIiIiYmIh4WCf3t4dnR8rd/5+vj2+Pf3+Pv9/v7+/f39+d6gdnBydXioin19fHx7h4eIiIiIiIaFgXx5dnV1dHWJsMzv+/3+/f38/f39++m4kXdz'
    'cXR2enqSgH19fHt7h4eHiIiIiIaGg357eHd2dXV1dXeFmrTM2uHYybiih3x3d3Zzdnh6e3t7e3x8fHt6hoeHiImJiYeGhYJ/e3l3dXR1dXV1dXR0'
    'dHRxcHBydnh4d3h7fHx7e3t7e3t7e3p5h4eHiImJiIeGhIOBgH16dnV0c3JzdXRzcnJycXJ1d3h7fICAfn18fX18fHt7e3p4h4eHh4aHhoWFhIOC'
    'gYB/fXl1c29vb25tbW1ubXB1e4CCgoJ+fX1+fn59fHt7enh3'
)
EAIR_TPL_G = np.frombuffer(base64.b64decode(EAIR_TPL_G_B64), np.uint8).reshape(48, 48)
EAIR_TPL_A = np.frombuffer(base64.b64decode(EAIR_TPL_A_B64), np.uint8).reshape(48, 48)
_ey, _ex = np.mgrid[0:48, 0:48]
EAIR_MASK = ((((_ex - 23.5) ** 2 + (_ey - 23.5) ** 2) < 22 ** 2) & ~((_ey >= 16) & (_ey <= 34))
             & ~((_ex < 14) & (_ey < 14))).astype(np.uint8)
