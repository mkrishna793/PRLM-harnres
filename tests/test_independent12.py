import json
import unittest
from copy import deepcopy

from smater_rplm.independent import verify

DC = dict(kind='dc_network', nodes=[['s','12 V','3 A'],['m','6 V','0 A'],
                                    ['g','0 V','-3 A']],
          branches=[['s','m','2 ohm','3 A','20 W'], ['m','g','2 ohm','3000 mA','20 W']])
PUMP = dict(kind='pump_line',flow='0.01 L/s',diameter='100 mm',length='10 m',
            density='1000 kg/m^3',viscosity='1 cP',roughness='0 mm',
            lift='5 m',minor_k=0,efficiency=0.8,head='5 m',power='612.916 mW',max_power='1 W')
CHANNEL = dict(kind='open_channel',bottom='2 m',side=1,slope=.001,manning_n=.02,
               flow='3.45383544 m^3/s',max_speed='1.2 m/s',height='1.3 m',
               min_freeboard='0.25 m',depth='1 m')
BEAM = dict(kind='simple_beam',span='4 m',points=[['2 m','10 kN']],udl='0 N/m',
            modulus='200 GPa',inertia='100000000 mm^4',left='5 kN',right='5 kN',
            peak_moment='10 kN*m',deflection='0.6666667 mm',max_moment='11 kN*m',
            max_deflection='2 mm',max_shear='6 kN')


class PhysicalChecks(unittest.TestCase):
    def check(self, spec, ok):
        before = deepcopy(spec)
        result = verify(spec)
        json.dumps(result, allow_nan=False)
        self.assertEqual(spec, before)
        self.assertEqual(result['status'], 'PASS' if ok else 'FAIL', result)
        self.assertTrue(result['checks'] if ok else result['diagnostics'])
        return result

    def test_accept_mixed_units(self):
        for case in (DC,PUMP,CHANNEL,BEAM):
            with self.subTest(kind=case['kind']):
                self.check(case, True)

    def test_dc_independent_residuals(self):
        for k, i, j, value in [('nodes',1,2,'10 mA'),('branches',1,3,'-3 A'),
                              ('branches',0,4,'17.9 W'),('nodes',2,0,'s'),
                              ('branches',0,0,'unlisted')]:
            spec=deepcopy(DC)
            spec[k][i][j]=value
            self.check(spec, False)
        self.check(dict(DC,nodes=DC['nodes']+[['x','0 V','0 A']]),False)

    def test_pump_turbulent_and_transition(self):
        # Smooth, Re=100000; Darcy f=0.0179898
        spec=dict(PUMP,flow='7.853981634 L/s',head='5.091721 m',power='490.21 W',max_power='1 kW')
        self.check(spec,True)
        for invalid in (dict(flow='0.23562 L/s'),dict(power='490 kW'),dict(max_power='490 W'),
                        dict(roughness='6 mm'),dict(efficiency=1.01)):
            self.check({**spec,**invalid},False)

    def test_channel_capacity_and_service(self):
        for invalid in (dict(depth='0.85 m'),dict(height='1.2 m'),dict(max_speed='1 m/s'),
                        dict(slope=0),dict(manning_n=-.03),dict(flow='20 m^3/s')):
            self.check({**CHANNEL,**invalid},False)

    def test_beam_udl_off_center_and_governing_limits(self):
        uniform=dict(BEAM,points=[],udl='2500 N/m',peak_moment='5 kN*m',deflection='0.416667 mm')
        self.check(uniform,True)
        offset=dict(BEAM,points=[['1 m','10 kN']],left='7.5 kN',right='2.5 kN',
                    max_shear='9 kN',peak_moment='7.5 kN*m',deflection='0.465847 mm')
        self.check(offset,True)
        for invalid in (dict(left='5 kN'),dict(max_moment='7.499 kN*m'),dict(right='6 kN'),
                        dict(max_shear='7 kN'),dict(max_deflection='0.4 mm'),
                        dict(points=[['-1 m','10000 N']])):
            self.check({**offset,**invalid},False)

    def test_closed_input_schema_and_nonfinite(self):
        for bad in (None,{},dict(DC,kind='unknown'),dict(DC,kind=[]),dict(BEAM,units='us'),
                    dict(CHANNEL,slope=True),dict(PUMP,efficiency=float('nan')),
                    dict(BEAM,span='4 N'),dict(PUMP,flow='1e9999 L/s'),
                    dict(CHANNEL,slope=float('inf')),dict(PUMP,diameter='1e-250 m'),
                    dict(BEAM,span='4'),dict(BEAM,span=4),dict(BEAM,span='4 m**999999999'),
                    dict(BEAM,span='4 bogusunit'),dict(BEAM,udl='1e-999 N/m')):
            self.check(bad,False)

    def test_refinement_discretization_error(self):
        mesh = dict(kind='mesh_convergence', quantity='pressure',
                    spacing=['40 mm','2 cm','0.01 m'],
                    values=['116 kPa','0.104 MPa','101000 Pa'],max_error='1.3 kPa')
        evidence = self.check(mesh,True)['evidence']
        self.assertAlmostEqual(evidence['order'],2.)
        self.assertAlmostEqual(evidence['extrapolated'],100000.)
        self.assertAlmostEqual(evidence['error_estimate'],1250.)
        for invalid in (dict(quantity='force'),dict(max_error='1.2 kPa'),
                        dict(values=['110 Pa','109 Pa','107 Pa']),
                        dict(values=['110 Pa','108 Pa','109 Pa']),
                        dict(values=['100 Pa','100 Pa','100 Pa']),
                        dict(spacing=['1 m','2 m','4 m']),
                        dict(spacing=['5 m','2 m','1 m'])):
            self.check({**mesh,**invalid},False)
