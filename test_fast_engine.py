import unittest, random, threading
from fast_engine import candidates, from_dense
class IndexTests(unittest.TestCase):
    def test_trimmed(self):
        r=random.Random(12)
        a=[r.getrandbits(63) for _ in range(90)]
        b=[h^3 for h in a[10:80]]
        c=[r.getrandbits(63) for _ in range(90)]
        data=[(str(i),0,from_dense([1920,1080,len(h)*6,h],6)) for i,h in enumerate((a,b,c))]
        self.assertEqual(candidates(data),[(0,1)])
    def test_cancel(self):
        stop=threading.Event();stop.set()
        self.assertEqual(candidates([],stop),[])
if __name__=="__main__":unittest.main()
