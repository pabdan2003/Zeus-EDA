pub(crate) struct Stamp<'a> {
    matrix: &'a mut [f64],
    rhs: &'a mut [f64],
    size: usize,
    stride: usize,
}

impl<'a> Stamp<'a> {
    pub(crate) fn new(matrix: &'a mut [f64], rhs: &'a mut [f64], size: usize, stride: usize) -> Self {
        Self { matrix, rhs, size, stride }
    }

    pub(crate) fn coefficient(&mut self, a: Option<usize>, b: Option<usize>, re: f64, im: f64) {
        if let (Some(a), Some(b)) = (a, b) {
            let index = (a * self.size + b) * self.stride;
            self.matrix[index] += re;
            if self.stride == 2 {
                self.matrix[index + 1] += im;
            }
        }
    }

    pub(crate) fn injection(&mut self, a: Option<usize>, re: f64, im: f64) {
        if let Some(a) = a {
            let index = a * self.stride;
            self.rhs[index] += re;
            if self.stride == 2 {
                self.rhs[index + 1] += im;
            }
        }
    }

    pub(crate) fn term(&mut self, a: Option<usize>, b: Option<usize>, value: f64) {
        self.coefficient(a, b, value, 0.0);
    }

    pub(crate) fn current(&mut self, node: Option<usize>, value: f64) {
        self.injection(node, value, 0.0);
    }

    pub(crate) fn branch(&mut self, a: Option<usize>, b: Option<usize>, k: Option<usize>) {
        self.term(a, k, 1.0);
        self.term(k, a, 1.0);
        self.term(b, k, -1.0);
        self.term(k, b, -1.0);
    }

    pub(crate) fn admittance(&mut self, a: Option<usize>, b: Option<usize>, re: f64, im: f64) {
        self.coefficient(a, a, re, im);
        self.coefficient(b, b, re, im);
        self.coefficient(a, b, -re, -im);
        self.coefficient(b, a, -re, -im);
    }

    pub(crate) fn diode(&mut self, a: Option<usize>, b: Option<usize>, g: f64, i: f64) {
        self.admittance(a, b, g, 0.0);
        self.current(a, -i);
        self.current(b, i);
    }
}
