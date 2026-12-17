-- Table and column descriptions. The agent reads these through its schema
-- tool, so they state business meaning and Vietnamese terms users will type.

BEGIN;

COMMENT ON TABLE users IS 'Login accounts (tài khoản). Not exposed to the agent.';
COMMENT ON COLUMN users.role IS 'admin = school administrator, teacher = giáo viên, student = học sinh';

COMMENT ON TABLE departments IS 'Subject departments (tổ, tổ bộ môn, tổ chuyên môn). Each teacher belongs to one.';

COMMENT ON TABLE teachers IS 'Teachers (giáo viên, thầy, cô). Each teacher belongs to one department.';
COMMENT ON COLUMN teachers.teacher_code IS 'Staff code (mã giáo viên), e.g. GV001';
COMMENT ON COLUMN teachers.gender IS 'M = nam, F = nữ';

COMMENT ON TABLE students IS
    'Students (học sinh, em, bạn; nam, nữ). Has no class, grade or school year: class membership per '
    'school year is in class_students, grade (khối) and class name (lớp) in classes.';
COMMENT ON COLUMN students.student_code IS 'Student code (mã học sinh), e.g. HS0001';
COMMENT ON COLUMN students.gender IS 'M = nam, F = nữ';
COMMENT ON COLUMN students.status IS
    'studying = đang học, transferred = chuyển trường, dropped_out = thôi học, graduated = đã tốt nghiệp';

COMMENT ON TABLE subjects IS
    'Subjects graded by score (môn, môn học): Toán, Ngữ văn (Văn), Tiếng Anh, Vật lý, Hóa học, Sinh học, '
    'Lịch sử, Địa lý, Giáo dục kinh tế và pháp luật, Tin học. Filter by code, not by name.';

COMMENT ON TABLE semesters IS
    'Semesters (học kỳ; năm học, năm nay, năm ngoái). The current semester is the one whose date range '
    'contains CURRENT_DATE.';
COMMENT ON COLUMN semesters.school_year IS 'School year (năm học), format "2025-2026"';
COMMENT ON COLUMN semesters.term IS '1 = học kỳ 1 (Sep-Jan), 2 = học kỳ 2 (Jan-May)';

COMMENT ON TABLE classes IS
    'Classes (lớp, lớp học, lớp chủ nhiệm) for one school year, by grade (khối 10, 11, 12). Same name '
    '(e.g. 10A1, 11A2) in another year is a different class.';
COMMENT ON COLUMN classes.name IS 'Class name (tên lớp), e.g. 10A1; starts with the grade level';
COMMENT ON COLUMN classes.grade_level IS 'Grade (khối): 10, 11 or 12';
COMMENT ON COLUMN classes.homeroom_teacher_id IS 'Homeroom teacher (giáo viên chủ nhiệm, GVCN)';

COMMENT ON TABLE class_students IS
    'Enrolment (sĩ số, danh sách lớp): which class a student is in for a school year (one class per year).';

COMMENT ON TABLE teaching_assignments IS
    'Teaching assignment (phân công giảng dạy, dạy, giáo viên bộ môn): which teacher teaches which subject '
    'to which class in which semester. Scores belong to an assignment: subject and semester of a score come from here.';

COMMENT ON TABLE scores IS
    'Scores (điểm, điểm thi, điểm kiểm tra; thường xuyên, giữa kỳ, cuối kỳ) on a 0-10 scale. Semester subject average (điểm trung bình môn học kỳ, Thông tư 22) = '
    '(sum of regular + 2 * midterm + 3 * final) / (count of regular + 5); '
    'it cannot be computed while the final score is missing.';
COMMENT ON COLUMN scores.score_type IS
    'regular = điểm đánh giá thường xuyên (ĐĐGtx), midterm = giữa kỳ (ĐĐGgk), final = cuối kỳ (ĐĐGck)';
COMMENT ON COLUMN scores.attempt IS 'Column number within the same score_type (lần thứ); always 1 for midterm and final';

COMMENT ON TABLE attendance IS
    'Absences and late arrivals (chuyên cần, điểm danh, vắng, nghỉ học, buổi vắng, đi muộn). Only exceptions '
    'are stored: no row means the student was present. No semester_id: filter a semester by date BETWEEN '
    'semesters.start_date AND semesters.end_date.';
COMMENT ON COLUMN attendance.status IS 'excused = vắng có phép, unexcused = vắng không phép, late = đi muộn';

COMMENT ON TABLE fee_invoices IS
    'Amounts a student must pay per semester (khoản thu, học phí, phải nộp, còn nợ, chưa nộp). Outstanding '
    'debt (công nợ, nợ) = amount - sum of payments (LEFT JOIN payments).';
COMMENT ON COLUMN fee_invoices.fee_type IS
    'tuition = học phí, health_insurance = bảo hiểm y tế, facilities = cơ sở vật chất, activities = hoạt động giáo dục';
COMMENT ON COLUMN fee_invoices.amount IS 'Amount due in VND';

COMMENT ON TABLE payments IS
    'Payments made against a fee invoice (nộp tiền, đã nộp, thanh toán, tiền đã đóng). One invoice can have '
    'several payments.';
COMMENT ON COLUMN payments.amount IS 'Amount paid in VND';
COMMENT ON COLUMN payments.method IS 'cash = tiền mặt, bank_transfer = chuyển khoản';

COMMIT;
