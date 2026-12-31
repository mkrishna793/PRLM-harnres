"""Offline coupled regression fixture. Values are synthetic, not design recommendations."""
from smater_rplm.sdk import install


def steps():
    # A flow feeds the pump and a full holding tank. The shaft also drives an electrical load.
    return [
        dict(requirement="current",name="dc_motor",fields={"power":"W","voltage":"V","eff":"1"},
             unit="A",expr="power/(voltage*eff)",mutant="power*eff/voltage",
             examples=[[dict(power=400,voltage=100,eff=.8),5],[dict(power=100,voltage=20,eff=1),5]],
             cases=[dict(power={"from":"shaft"},voltage=100,eff=.8)]),
        dict(requirement="reaction",kernel="beam.reaction",cases=[dict(load={"from":"weight"})]),
        dict(requirement="weight",name="stored_water",
             fields={"q":"m3/s","duration":"s","density":"kg/m3","gravity":"m/s2"},
             unit="N",expr="density*q*duration*gravity",mutant="0.5*density*q*duration*gravity",
             examples=[[dict(q=.001,duration=100,density=1000,gravity=10),1000],
                       [dict(q=.002,duration=10,density=1000,gravity=10),200]],
             cases=[dict(q={"from":"peak"},duration=10,density=1000,gravity=9.80665)]),
        dict(requirement="shaft",kernel="pump.power",
             cases=[dict(flow={"from":"peak"},head=10,rho=1000,eta=.8)]),
        dict(requirement="peak",kernel="runoff.flow",cases=[dict(C=.5,intensity=.00002,area=1000)])]


def main():
    import json, math
    api=install().rlb
    receipt=api.solve(steps())
    check=api.replay(json.loads(json.dumps(receipt,sort_keys=True)))
    expected=dict(peak=.01,weight=980.665,reaction=490.3325,shaft=1225.83125,current=15.322890625)
    for k,x in expected.items():
        if not math.isclose(check["values"][k][0],x,rel_tol=1e-10):
            raise ValueError("Unexpected fixture value for "+k)
    print(json.dumps({k:[check["values"][k][0],check["units"][k]] for k in check["order"]}))


if __name__=="__main__":
    main()
